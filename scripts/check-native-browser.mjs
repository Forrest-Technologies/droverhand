// Smoke-test the trimmed publish under the server's exact CSP, served at the root as Drover's server serves it. Build
// Drover.Presentation.Tests first for its Playwright runtime, or name another copy of the same Playwright version in
// DROVER_PLAYWRIGHT. DROVER_BROWSER_FORMS_ONLY=1 runs the form scenes. DROVER_BROWSER_SHARED_CARDS_ONLY=1 runs
// the approval, takeover, file, and delegation scenes. Both modes use both widths and both themes.
//
// With DROVER_LIVE_ORIGIN set to a running Drover server, it instead captures each scene of the JSON file
// DROVER_LIVE_SCENES against that server's real data, signed in as DROVER_LIVE_EMAIL / DROVER_LIVE_PASSWORD when given:
// <scene>-<width>-<theme>.png under the folder in argv[2]. See captureLive at the end of this file.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import fs from 'node:fs/promises';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import zlib from 'node:zlib';

const repository = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const published = path.resolve(process.argv[2] ?? 'artifacts/native/wwwroot');
const pictures = path.resolve(process.argv[3] ?? 'artifacts/native-smoke');
const webRoot = published;
const formsOnly = process.env.DROVER_BROWSER_FORMS_ONLY === '1';
const sharedCardsOnly = process.env.DROVER_BROWSER_SHARED_CARDS_ONLY === '1';
const onlyScenes = process.env.DROVER_BROWSER_SCENES
    ? process.env.DROVER_BROWSER_SCENES.split(',').map(scene => scene.trim()).filter(Boolean)
    : null;
const sharedCardScenes = ['conversation-approval', 'conversation-takeover', 'conversation-file-card', 'conversation-delegation'];
const { chromium } = await import(process.env.DROVER_PLAYWRIGHT ?? path.join(repository, 'tests/Drover.Presentation.Tests/bin/Release/net11.0/.playwright/package/index.mjs'));
if (process.env.DROVER_LIVE_ORIGIN) {
    await captureLive(process.env.DROVER_LIVE_ORIGIN, published);
    process.exit(0);
}
const previewOrigin = 'https://preview.other.test';
const headersSource = await fs.readFile(path.join(repository, 'src/Drover.Server/Security/SecurityHeaders.cs'), 'utf8');
const policyDefinition = headersSource.match(/private const string ContentSecurityPolicy =([\s\S]*?);\r?\n/)[1];
const policy = `${[...policyDefinition.matchAll(/"([^"\n]*)"/g)].map(match => match[1]).join('')}; frame-src ${previewOrigin}`;
assert(policy.includes("script-src 'self' 'wasm-unsafe-eval'"));
const previewEndpointsSource = await fs.readFile(path.join(repository, 'src/Drover.Server/Files/PreviewFileEndpoints.cs'), 'utf8');
const previewPolicyBlock = previewEndpointsSource.match(/private static readonly string previewPolicy = string\.Join\(' ',([\s\S]*?)\);/)[1];
const previewBasePolicy = [...previewPolicyBlock.matchAll(/"([^"\n]*)"/g)].map(match => match[1]).join(' ');
const mime = { '.html': 'text/html', '.js': 'text/javascript', '.wasm': 'application/wasm', '.json': 'application/json', '.manifest': 'application/json', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.ttf': 'font/ttf' };
const server = http.createServer(async (request, response) => {
    const pathname = decodeURIComponent(new URL(request.url, 'http://localhost').pathname);
    const outreachApproval = pathname === `/api/spaces/${spaceId}/runs/${outreachRunId}/events`;
    if (outreachApproval || pathname === `/api/spaces/${spaceId}/runs/${approvalRunId}/events`) {
        response.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' });
        response.flushHeaders();
        const after = Number(request.headers['last-event-id'] ?? 0);
        const events = outreachApproval ? [...outreachApprovalEvents, ...outreachAnswerEvents]
            : [...approvalInitialEvents, ...approvalAnswerEvents];
        sendApprovalEvents(response, events.filter(event => event.seq > after));
        const streams = outreachApproval ? outreachStreams : approvalStreams;
        streams.add(response);
        response.on('close', () => streams.delete(response));
        return;
    }
    if (pathname === `/api/spaces/${spaceId}/files/${sampleAudio.id}`) {
        const download = new URL(request.url, 'http://localhost').searchParams.get('download') === 'true';
        response.writeHead(200, {
            'Content-Type': download ? 'application/octet-stream' : 'audio/mpeg',
            'Content-Disposition': `${download ? 'attachment' : 'inline'}; filename="${sampleAudio.name}"`,
            'Content-Length': sampleAudioBytes.length,
        }).end(sampleAudioBytes);
        return;
    }
    const relative = pathname.replace(/^\//, '');
    let file = path.resolve(webRoot, relative);
    response.setHeader('Content-Security-Policy', policy);
    response.setHeader('X-Content-Type-Options', 'nosniff');
    response.setHeader('Cache-Control', 'no-store');
    if (!file.startsWith(`${webRoot}${path.sep}`) && file !== webRoot) {
        response.writeHead(404).end();
        return;
    }
    try {
        if (!path.extname(relative)) {
            file = path.join(webRoot, 'index.html');
        }
        const bytes = await fs.readFile(file);
        response.setHeader('Content-Type', mime[path.extname(file)] ?? 'application/octet-stream');
        response.end(bytes);
    } catch {
        response.writeHead(404).end();
    }
});
// Some Playwright calls (keyboard input, evaluate, close) have no timeout of their own. If the browser stops answering,
// this watchdog ends the check with the last step it reached instead of letting it hang until the job limit.
const stallLimit = 5 * 60 * 1000;
let lastStep = 'starting the browser';
let stallTimer;
function progress(step) {
    lastStep = step;
    clearTimeout(stallTimer);
    stallTimer = setTimeout(() => {
        process.stderr.write(`The browser check made no progress for ${stallLimit / 60000} minutes after: ${lastStep}\n`);
        process.exit(1);
    }, stallLimit);
    stallTimer.unref();
}
progress(lastStep);
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const origin = `http://127.0.0.1:${server.address().port}`;
const browser = await chromium.launch({ headless: true, ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE } : {}), args: ['--no-sandbox'] });
const spaceId = '00000000-0000-7000-8000-0000000000b1';
const previewApiRequests = [];
const unsettledRequests = new Set();
const botId = '0196f1a0-0000-7000-8000-000000000004';
const sheetFileId = '0196f1a0-0000-7000-8000-0000000000c1';
// How many times the client has read a bot's picture or sheet through its own requests.
let legacySheetReads = 0;
const lookPictureFileId = '0196f1a0-0000-7000-8000-0000000000c2';
// The sample look: four poses in one sheet, two across, each one flat colour, so the colour a head is drawn in says
// which pose it shows. Every state holds one pose but Talking, which goes from one pose to another and back.
const lookStates = [
    'Rest', 'Thinking', 'Writing', 'Tool', 'Waiting', 'Idle', 'Failed',
    'Talking', 'Yes', 'No', 'Excited', 'Curious', 'Sorry',
];
const sheetColours = [[200, 40, 40], [40, 160, 60], [40, 80, 200], [220, 180, 40]];
const sampleSheet = {
    frameWidth: 16,
    frameHeight: 16,
    states: Object.fromEntries(lookStates.map((state, index) => [state, state === 'Talking'
        ? [{ frame: 3, milliseconds: 400 }, { frame: 0, milliseconds: 400 }]
        : [{ frame: index % 4, milliseconds: 500 }]])),
};
const sampleSheetPng = flatSheetPng(sheetColours, 16);
const savedAvatar = { fileId: lookPictureFileId, sheetFileId, sheet: sampleSheet };
const connectionId = '0196f1a0-0000-7000-8000-000000000003';
const modelSignInAttemptId = '0196f1a0-0000-7000-8000-000000000073';
const fastConnectionId = '0196f1a0-0000-7000-8000-000000000013';
const largeConnectionId = '0196f1a0-0000-7000-8000-000000000023';
const htmlFileId = '0196f1a0-0000-7000-8000-0000000000f1';
const person = { userId: '00000000-0000-7000-8000-0000000000a1', email: 'sample@example.test', displayName: 'Sample person', spaces: [{ id: spaceId, kind: 'personal', name: 'Sample space', handle: 'sample', role: 'owner' }] };
// Routines relative to now, so the screen groups them under Today and Tomorrow whenever the check runs.
const hoursFromNow = hours => new Date(Date.now() + hours * 3600000).toISOString();
const atNoon = daysAhead => {
    const day = new Date();
    day.setDate(day.getDate() + daysAhead);
    day.setHours(12, 0, 0, 0);
    return day.toISOString();
};
const sampleRoutine = (number, cron, prompt, enabled, nextRunAt, lastOutcome = null) => ({
    id: `0196f1a0-0000-7000-8000-00000000030${number}`, botId, ownerUserId: person.userId,
    cron, timeZone: 'UTC', prompt, threadMode: 'new_thread', enabled, nextRunAt,
    lastRunAt: lastOutcome ? hoursFromNow(-20) : null, lastOutcome,
});
const routinesSample = [
    sampleRoutine(1, '0 9 * * *', 'Sample check for overdue invoices.', true, hoursFromNow(0.1), 'silent'),
    sampleRoutine(2, '30 17 * * 1-5', 'Sample summary of the day, in three lines.', true, atNoon(1)),
    sampleRoutine(3, '*/45 * * * 1', 'Sample custom expression for a weekly sweep.', true, atNoon(3)),
    sampleRoutine(4, '0 6 * * *', 'Sample morning briefing, switched off.', false, null),
];
const deviceZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
const timeZoneSample = [
    ['Africa/Abidjan', 0], ['America/New_York', -300], ['Asia/Kolkata', 330], ['Asia/Tokyo', 540], ['Europe/Berlin', 60],
    ['Europe/London', 0], ['UTC', 0], [deviceZone, -new Date().getTimezoneOffset()],
].filter(([id], index, all) => all.findIndex(([other]) => other === id) === index).map(([id, offsetMinutes]) => ({ id, offsetMinutes }));

const connection = { id: connectionId, name: 'Sample connection', kind: 'venice', baseUrl: null, hasKey: true, status: 'ready', defaultModel: 'sample-model', balances: [], balanceReadAt: null, lastCheckedAt: '2026-11-18T00:00:00Z' };
// The kinds the server offers, in the contract's shape. The compatible kind carries two named providers made up for the
// check and marked as samples: one hosted with a key page, one on the person's own machine with no key.
const providerKinds = [
    { kind: 'venice', displayName: 'Venice', keyRule: 'required', addressRule: 'fixed', addressHint: null, keyHint: 'Made in your Venice account, under API keys.', reportsCapabilities: true, namedProviders: [], signIn: false },
    {
        kind: 'openai_compatible', displayName: 'Compatible endpoint', keyRule: 'optional', addressRule: 'required',
        addressHint: 'The address of the server, starting with http:// or https://.', keyHint: 'Leave this empty if the server needs no key.', reportsCapabilities: false,
        namedProviders: [
            { id: 'sample-hosted', displayName: 'Sample hosted provider', address: 'https://hosted.example.test/v1', keyRule: 'required', keyPage: 'https://keys.example.test/', local: false },
            { id: 'sample-local', displayName: 'Sample local server', address: 'http://localhost:9/v1', keyRule: 'none', keyPage: null, local: true },
        ],
        signIn: false,
    },
];
const signInKind = {
    kind: 'sample_plan_signin', displayName: 'Sample plan', keyRule: 'required', addressRule: 'fixed',
    addressHint: null, keyHint: null, reportsCapabilities: false, namedProviders: [], signIn: true,
    signInName: 'Sample', usagePage: 'https://auth.example.test/usage', personalPlan: true, signInReturn: null,
};
// A server with three kinds and nothing named, so the choice is a segmented control. The third kind is a sample: a
// required address and an optional key, a kind the client has never heard of.
const fewProviderKinds = [
    providerKinds[0],
    { ...providerKinds[1], namedProviders: [] },
    { kind: 'sample-third', displayName: 'Sample third', keyRule: 'optional', addressRule: 'required', addressHint: 'Sample address hint.', keyHint: 'Sample key hint.', reportsCapabilities: false, namedProviders: [] },
];
// Four choices (Venice, two named providers, another compatible server) are segments; this adds a fifth, so it is a list.
const manyProviderKinds = [
    providerKinds[0],
    {
        ...providerKinds[1],
        namedProviders: [
            ...providerKinds[1].namedProviders,
            { id: 'sample-optional', displayName: 'Sample optional key', address: 'http://localhost:10/v1', keyRule: 'optional', keyPage: null, local: true },
        ],
    },
];
const bot = { id: botId, name: 'Sample bot', handle: 'sample-bot', instructions: 'Sample instructions', modelConnectionId: connectionId, model: 'sample-model', status: 'active' };
// The last member needs room for its name alongside its paused state and its own Add action.
const sampleBranch = [{ ...bot, purpose: 'Sample team lead' }];
for (const role of ['research', 'markets', 'accounts', 'invoices', 'review', 'accounts reviewer']) {
    sampleBranch.push({
        ...bot, id: `0196f1a0-0000-7000-8000-00000000060${sampleBranch.length}`, parentBotId: sampleBranch.at(-1).id,
        name: `Sample ${role}`, handle: `sample-bot-${sampleBranch.length}`,
    });
}
sampleBranch.at(-1).status = 'paused';
const botDetail = {
    ...bot, avatar: {}, descriptionForBots: 'Sample purpose', modelSettings: { webSearch: 'off' },
    memorySettings: { compaction: 'off' }, sandboxPolicy: 'own',
    sandboxSettings: { network: 'off', allowedHosts: [] }, sandboxSharedWith: [], buildLimits: {}, runLimits: {},
};
// What the space adds to every bot, one block of it off, and the person's own style. All of it is sample text.
const spaceInstructions = {
    blocks: [
        { id: '0196f1a0-0000-7000-8000-0000000001a1', name: 'Sample tone', text: 'Sample: answer in a friendly, plain tone.', enabled: true },
        { id: '0196f1a0-0000-7000-8000-0000000001a2', name: 'Sample sources', text: 'Sample: name the file or page each fact comes from.', enabled: true },
        { id: '0196f1a0-0000-7000-8000-0000000001a3', name: 'Sample closed day', text: 'Sample: the office is closed on Friday.', enabled: false },
    ],
    defaultStyle: 'Sample default style: keep answers short.',
};
const outputStyle = { text: 'Sample style: lead with the answer, then the steps.' };
// What a new bot starts with, read by the Bot defaults page and by the bot editor in its own scenes. Memory is on, so
// the sample bot, which has none, has its own; bots may not choose a wider sandbox than the default.
const spaceBotDefaults = {
    defaults: {
        modelConnectionId: connectionId, model: 'sample-model', memoryEnabled: true, memoryChangeable: true, voice: null,
        sandboxPolicy: 'private', sandboxNetwork: 'off', sandboxDesktop: false, sandboxChangeable: false,
        maxSteps: 25, maxTokens: 200000, maxDelegations: null, limitsChangeable: true,
    },
    openNetworkAllowed: true,
    desktopAllowed: true,
};
const firstBotDefaults = {
    defaults: {
        modelConnectionId: null, model: null, memoryEnabled: false, memoryChangeable: true, voice: null,
        sandboxPolicy: 'none', sandboxNetwork: 'off', sandboxDesktop: false, sandboxChangeable: true,
        maxSteps: null, maxTokens: null, maxDelegations: null, limitsChangeable: true,
    },
    openNetworkAllowed: true,
    desktopAllowed: true,
};
// The bots a save that locks a default would bring down to it.
const botDefaultsLockList = {
    setting: 'lock',
    changes: [
        { botId, botName: 'Sample bot', now: 'Remembers people; Own sandbox, open internet', after: 'Remembers nothing; Own sandbox, no network' },
    ],
    fingerprint: 'sample-lock',
};
const botDefaultsMemoryList = {
    setting: 'memory',
    changes: [
        { botId, botName: 'Sample bot', now: 'Remembers nothing', after: 'Remembers people' },
        { botId: '0196f1a0-0000-7000-8000-0000000001b2', botName: 'Sample helper', now: 'Remembers nothing', after: 'Remembers people' },
    ],
    fingerprint: 'sample',
};
// The space's approval level, read by the Approvals page and by the bot editor's Tools section.
const spaceApprovals = { level: 'risky', locked: false, available: ['writes', 'risky', 'never'], inForce: 'risky' };
const initiativePlan = Array.from({ length: 45 }, (_, index) => ({
    id: `0196f1a0-0000-7000-8000-${String(index + 1).padStart(12, '0')}`,
    list: 'goals',
    text: `Sample goal ${index + 1}`,
    due: null,
    source: 'person',
    sourceRef: null,
    updatedAt: `2026-11-18T00:${String(index % 60).padStart(2, '0')}:00Z`,
}));
const initiative = {
    botAllowed: true,
    deploymentAllowed: true,
    level: 'draft',
    sources: ['conversations', 'notes', 'tool_reads'],
    quietHours: { start: '21:00', end: '07:00', timeZone: 'UTC' },
    briefTime: '08:00',
    dailyBudget: { cost: null, tokens: null },
    budgetSpent: false,
    spend: { cost: 0, currency: 'USD', inputTokens: 120, outputTokens: 30, hasUnpricedCalls: false },
    actAfterUntrusted: 'ask',
    mutedTopics: [],
    kinds: { morningBrief: true, headsUp: true, readyDraft: true },
    dreamApply: 'review',
    plan: initiativePlan,
    lastBriefSent: false,
};
const longBotInstructions = Array.from({ length: 45 }, (_, index) => `Sample instruction ${index + 1}.`).join('\n');
// The picker fixture: three connections the person can use (the second with 120 models, to prove the one list needs no
// cap), one that needs signing in, two favorites, and efforts and web search on some models. All of it is sample data.
const signInConnectionId = '0196f1a0-0000-7000-8000-000000000033';
const pickerEfforts = ['low', 'medium', 'high'];
const secondConnectionName = 'Sample second connection';
const thirdConnectionName = 'Sample third connection';
const longModelName = 'Sample model whose display name runs on far past what a footer chip can hold';
const pickerBatchSize = 120;
const batchName = index => `Sample batch ${String(index + 1).padStart(3, '0')}`;
const conversationModels = [
    {
        model: bot.model, name: 'Sample default', connectionId, provider: 'Sample connection', kindName: 'Sample kind',
        reasoningEfforts: pickerEfforts, webSearch: true, favorite: true,
    },
    { model: 'sample-vendor/sample-quick', name: 'Sample quick', connectionId, provider: 'Sample connection', kindName: 'Sample kind' },
    ...Array.from({ length: pickerBatchSize }, (_, index) => ({
        model: `sample-vendor/sample-batch-${String(index + 1).padStart(3, '0')}`, name: batchName(index),
        connectionId: fastConnectionId, provider: secondConnectionName, kindName: 'Sample kind',
        reasoningEfforts: index % 3 === 0 ? pickerEfforts : null, favorite: index === 4,
    })),
    {
        model: 'shared-model', name: 'Sample large model', connectionId: largeConnectionId, provider: thirdConnectionName,
        kindName: 'Sample other kind', reasoningEfforts: pickerEfforts,
    },
    { model: 'sample-other/sample-long', name: longModelName, connectionId: largeConnectionId, provider: thirdConnectionName, kindName: 'Sample other kind' },
];
const unavailableConnections = [{
    connectionId: signInConnectionId, name: 'Sample sign in connection', kindName: 'Sample kind',
    problem: 'Sign in to use this connection.', action: 'sign-in',
}];
// What a connection's own model list says, for the bot editor: the same models, in the catalog's shape.
const catalogOf = id => conversationModels.filter(model => model.connectionId === id).map(model => ({
    model: model.model, displayName: model.name,
    capabilities: {
        contextSize: 128000, maxOutputSize: 8192, toolCalling: true, streaming: true, vision: false,
        reasoning: Boolean(model.reasoningEfforts), reasoningEfforts: model.reasoningEfforts ?? [],
        structuredOutput: true, webSearch: Boolean(model.webSearch),
    },
    price: { inputPerMillion: 1, outputPerMillion: 2, cachedInputPerMillion: null, currency: 'USD' },
    privacyMode: null, traits: [], state: 'available', lastSeenAt: '2026-11-18T00:00:00Z',
}));
// The sample conversation's last run finished in nine seconds, so its time stands in the bar under the composer.
const thread = {
    id: '0196f1a0-0000-7000-8000-000000000005', botId, lastActivityAt: '2026-11-18T00:00:00Z', isMain: true,
    lastRunTiming: {
        runId: '0196f1a0-0000-7000-8000-0000000000a9', status: 'completed',
        startedAt: '2026-11-17T23:59:51Z', finishedAt: '2026-11-18T00:00:00Z',
    },
};
const sideLinkThread = {
    ...thread, id: '0196f1a0-0000-7000-8000-000000000098', isMain: false, title: 'Sample side chat', lastRunTiming: null,
};
const olderSideChat = {
    ...sideLinkThread, id: '0196f1a0-0000-7000-8000-000000000097',
    title: 'Sample older side chat', lastActivityAt: '2026-11-17T00:00:00Z',
};
const messages = [{
    id: '0196f1a0-0000-7000-8000-000000000006', threadId: thread.id, position: 1, role: 'assistant',
    parts: [{ kind: 'text', text: 'Sample reply from the conversation history.' }], createdAt: thread.lastActivityAt,
}];
const reactionReplyId = '0196f1a0-0000-7000-8000-0000000000e1';
const reactionPersonId = '0196f1a0-0000-7000-8000-0000000000e2';
const reactionMessages = [
    {
        id: reactionReplyId, threadId: thread.id, position: 1, role: 'assistant',
        parts: [{ kind: 'text', text: 'Here is the sample plan.' }], createdAt: thread.lastActivityAt,
        runPrincipalUserId: person.userId, reactions: [],
    },
    {
        id: reactionPersonId, threadId: thread.id, position: 2, role: 'user',
        parts: [{ kind: 'text', text: 'Show me the plan.' }], createdAt: thread.lastActivityAt,
        authorUserId: person.userId, reactions: [],
    },
];
// Messages a bot wrote on its own, as the server lists them: each carries what the person has said about it.
const outreachDraftThreadId = '0196f1a0-0000-7000-8000-0000000000f9';
const outreachRunId = '0196f1a0-0000-7000-8000-0000000000fa';
const outreachCallId = '0196f1a0-0000-7000-8000-0000000000fb';
const outreachArguments = JSON.stringify({ command: 'sample check 1' });
let outreachAnswerEvents = [];
const outreachStreams = new Set();
const outreachDraft = {
    ...sideLinkThread, id: outreachDraftThreadId, title: 'Sample approval side chat', activeRunId: outreachRunId,
};
const conversationThreadIds = [thread.id, sideLinkThread.id, outreachDraftThreadId];
const outreachMessages = [
    {
        id: '0196f1a0-0000-7000-8000-0000000000f1', threadId: thread.id, position: 1, role: 'assistant',
        parts: [{ kind: 'text', text: 'Sample heads-up: the sample review moves to 3 pm.' }], createdAt: thread.lastActivityAt,
        runPrincipalUserId: person.userId, reactions: [],
        outreach: { kind: 'heads_up', state: 'sent', feedback: 'useful', draftThreadId: null },
    },
    {
        id: '0196f1a0-0000-7000-8000-0000000000f2', threadId: thread.id, position: 2, role: 'assistant',
        parts: [{ kind: 'text', text: 'Sample open loop: the sample report is still waiting on a reply.' }], createdAt: thread.lastActivityAt,
        runPrincipalUserId: person.userId, reactions: [],
        outreach: { kind: 'open_loop', state: 'sent', feedback: null, draftThreadId: null },
    },
    {
        id: '0196f1a0-0000-7000-8000-0000000000f3', threadId: thread.id, position: 3, role: 'assistant',
        parts: [{ kind: 'text', text: 'Sample draft: a reply to the sample report is ready for you to look at.' }], createdAt: thread.lastActivityAt,
        runPrincipalUserId: person.userId, reactions: [],
        outreach: {
            kind: 'draft_ready', state: 'sent', feedback: null, draftThreadId: outreachDraftThreadId,
            approval: { toolCallId: outreachCallId, state: 'pending', arguments: outreachArguments },
        },
    },
];
const reactionOrder = ['love', 'good', 'bad', 'laugh', 'emphasis', 'question'];
const withReaction = (reactions, key) => {
    const opposite = key === 'good' ? 'bad' : key === 'bad' ? 'good' : null;
    const next = reactions.filter(reaction => reaction.key !== opposite && reaction.key !== key)
        .map(reaction => ({ ...reaction }));
    next.push({ key, count: 1, mine: true });
    return next.sort((left, right) => reactionOrder.indexOf(left.key) - reactionOrder.indexOf(right.key));
};
const withoutReaction = (reactions, key) => {
    const found = reactions.find(reaction => reaction.key === key);
    if (!found || !found.mine) { return reactions; }
    return found.count > 1
        ? reactions.map(reaction => reaction.key === key ? { ...reaction, count: reaction.count - 1, mine: false } : reaction)
        : reactions.filter(reaction => reaction.key !== key);
};
// A run the sample bot holds in progress once a message is sent, so the composer shows Stop. Its events never end.
const heldRun = {
    id: '0196f1a0-0000-7000-8000-000000000009', threadId: thread.id, botId, rootRunId: '0196f1a0-0000-7000-8000-000000000009',
    status: 'running', statusReason: null, error: null, attempt: 1, lastEventSeq: 0,
    usage: { input: 0, output: 0, cached: 0, cost: 0 }, startedAt: '2026-11-18T00:00:01Z', finishedAt: null,
};
const queuedFollowUp = {
    id: '0196f1a0-0000-7000-8000-000000000919', threadId: thread.id, position: null, role: 'user',
    authorUserId: person.userId, steerableRunId: heldRun.id, parts: [{ kind: 'text', text: 'Sample follow-up' }], createdAt: thread.lastActivityAt,
};
const sampleFile = {
    id: '0196f1a0-0000-7000-8000-000000000007', name: 'sample-preview.md',
    contentType: 'text/markdown', kind: 'text', size: 120,
};
const panelFile = {
    id: '0196f1a0-0000-7000-8000-000000000008', name: 'sample-panel.png',
    contentType: 'image/png', kind: 'image', size: 80, width: 16, height: 16,
};
const sampleAudio = {
    id: '0196f1a0-0000-7000-8000-0000000000a9', name: 'sample-tone.mp3',
    contentType: 'audio/mpeg', kind: 'other', size: 432,
};
// A short, generated 440 Hz tone with no metadata, encoded as MP3.
const sampleAudioBytes = Buffer.from([
    '/+MYxAAK+I7FuUMAAqoFKLbQHd3d3P4iIifu7u//1wMDA3NQQOIg+D78EHXf4Y4DfpDHLv5zp93SJoc4WcQ3/GVEJRyhC3+D',
    '/+MYxA8QmUKQAZRQAG8H6ge5ABlxEnAPiYDmR1gd6mHvgGgCQCorCKC6//IR6KpEPh8ab//5CgNCUJA1/4lOg1W0AAWyC2TV',
    '/+MYxAcNwJ5yWdUAAvb//UZEWNiHBdIGzQGARIBhnpAY6EABwiDIw7ybIiXTnW/0f7f9///t+/1f//+v6QaAAAcIXfYf6vt/',
    '/+MYxAsPAKJbGVYAAJcEJBsiFwuECABYGDEI4GFsWoGg1ZYGYgFgowN7hZsQjG2soen/fuof/T93/9P/++v/QTd/8wWeJu4I',
    '/+MYxAoOcSKwAZNQANJJ0AOJCoYDjA1PGY/f4bCwRjUfmf/+XMJBYCf+SPgRB//8CIPgRDf/96L0X///oQWqD+Uv5jGoZ5Sl',
    '/+MYxAsM8KKUUcUIAC6CQeFlAUARZQ6UYDQcLPKgrDUGj2VBXiI8qVBXiI9rBXlj3DXU/kupTEFNRTQuMFVVVVVVVVVVVVVV',
].join(''), 'base64');
const oldPanelFile = {
    id: '0196f1a0-0000-7000-8000-000000000018', name: 'sample-older-panel.png',
    contentType: 'image/png', kind: 'image', size: 80,
};
const retryPicture = {
    id: '0196f1a0-0000-7000-8000-00000000000b', name: 'sample-retry.png',
    contentType: 'image/png', kind: 'image', size: 80, width: 16, height: 16,
};
const exhaustedPicture = {
    id: '0196f1a0-0000-7000-8000-00000000000c', name: 'sample-retry-exhausted.png',
    contentType: 'image/png', kind: 'image', size: 80, width: 16, height: 16,
};
const concurrentPictures = Array.from({ length: 4 }, (_, index) => ({
    id: `0196f1a0-0000-7000-8000-${String(index + 13).padStart(12, '0')}`,
    name: `sample-concurrent-${index + 1}.png`,
    contentType: 'image/png', kind: 'image', size: 80, width: 16, height: 16,
}));
const exchangedFiles = [
    ...[panelFile, oldPanelFile].map(file => ({
        file, threadId: thread.id, messageId: messages[0].id,
        inMainConversation: true, fromBot: true, sharedAt: thread.lastActivityAt,
    })),
    {
        file: { id: htmlFileId, name: 'report.html', contentType: 'text/html', kind: 'other', size: 128 },
        threadId: thread.id, messageId: messages[0].id,
        inMainConversation: true, fromBot: true, sharedAt: thread.lastActivityAt,
    },
];
const samplePng = 'iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAFUlEQVR4nGNg2HCBNDSqYVTD8NUAAFV1gBC4fs/iAAAAAElFTkSuQmCC';
const sampleImageAddress = 'https://preview-image.example.test/sample.png';
messages[0].parts.push({ kind: 'file', fileId: sampleFile.id, file: sampleFile });
messages[0].parts.push(...concurrentPictures.map(file => ({ kind: 'file', fileId: file.id, file })));
messages[0].parts.push({ kind: 'file', fileId: retryPicture.id, file: retryPicture });
messages[0].parts.push({ kind: 'file', fileId: exhaustedPicture.id, file: exhaustedPicture });
messages[0].parts.push({ kind: 'file', fileId: sampleAudio.id, file: sampleAudio });
messages[0].parts.push({ kind: 'file', fileId: oldPanelFile.id, file: oldPanelFile });
const searchTopMessageId = '0196f1a0-0000-7000-8000-000000000101';
const searchBottomMessageId = '0196f1a0-0000-7000-8000-000000000125';
const unusableReplyId = '0196f1a0-0000-7000-8000-000000000204';
const rawDsmlEnvelope = '<\uFF5CDSML\uFF5Ccalls>\n<\uFF5CDSML\uFF5Cinvoke name="sandbox.run">\n<\uFF5CDSML\uFF5Cparameter name="command" string="true">ls -la</\uFF5CDSML\uFF5Cparameter>\n</\uFF5CDSML\uFF5Cinvoke>\n</\uFF5CDSML\uFF5Ccalls>';
const quotedDsmlSample = 'Here is a DSML example:\n\n```xml\n<\uFF5CDSML\uFF5Ccalls>\n<\uFF5CDSML\uFF5Cinvoke name="sandbox.run">\n<\uFF5CDSML\uFF5Cparameter name="command">ls</\uFF5CDSML\uFF5Cparameter>\n</\uFF5CDSML\uFF5Cinvoke>\n</\uFF5CDSML\uFF5Ccalls>\n```';
const cutOffDsmlRequest = '<\uFF5CDSML\uFF5Ccalls>\n<\uFF5CDSML\uFF5Cinvoke name="sandbox.run">\n<\uFF5CDSML\uFF5Cparameter name="command" string="true">ls -la /handoff-sample';
const helperBotId = '0196f1a0-0000-7000-8000-000000000205';
const spaceRule = (id, name, extra) => ({
    id, botId: null, botName: '', inherited: true, name, enabled: true, position: 0, checkpoint: 'before_tool', effect: 'ask',
    conditions: [{ kind: 'tool_kind', toolKinds: ['write', 'critical'] }], notes: [], allBots: true, locked: false, offFor: [], ...extra,
});
const spaceRules = [
    spaceRule('0196f1a0-0000-7000-8000-0000000000b1', 'Sample: ask before anything that writes', { locked: true }),
    spaceRule('0196f1a0-0000-7000-8000-0000000000b2', 'Sample: ask before a critical tool', {
        position: 1, conditions: [{ kind: 'tool_kind', toolKinds: ['critical'] }], offFor: [helperBotId],
    }),
];
const helperBot = { id: helperBotId, name: 'Sample helper', handle: 'sample-helper', instructions: 'Sample instructions', modelConnectionId: connectionId, model: 'sample-model', status: 'active' };
const handoffParentRunId = '0196f1a0-0000-7000-8000-000000000206';
const handoffCallId = '0196f1a0-0000-7000-8000-000000000207';
const handoffChildRunId = '0196f1a0-0000-7000-8000-000000000208';
const handoffChildThreadId = '0196f1a0-0000-7000-8000-000000000209';
const handoffTask = 'List the workspace files.';
const handoffArguments = JSON.stringify({ bot_id: helperBotId, task: handoffTask });
const handoffToolEvents = [
    { seq: 1, runId: handoffParentRunId, type: 'tool.requested', createdAt: thread.lastActivityAt,
        data: JSON.stringify({ toolCallId: handoffCallId, toolName: 'delegate', title: 'Hand work to a bot', arguments: handoffArguments, effect: 'allow' }) },
    { seq: 2, runId: handoffParentRunId, type: 'delegation.started', createdAt: thread.lastActivityAt,
        data: JSON.stringify({ toolCallId: handoffCallId, childRunId: handoffChildRunId, childBotId: helperBotId, childThreadId: handoffChildThreadId }) },
    { seq: 3, runId: handoffChildRunId, type: 'run.started', createdAt: thread.lastActivityAt,
        data: JSON.stringify({ status: 'running', reason: null, error: null, attempt: 1, usage: null }) },
    { seq: 4, runId: handoffChildRunId, type: 'run.completed', createdAt: thread.lastActivityAt,
        data: JSON.stringify({ status: 'completed', reason: null, error: null, attempt: 1, usage: null }) },
    { seq: 5, runId: handoffParentRunId, type: 'delegation.completed', createdAt: thread.lastActivityAt,
        data: JSON.stringify({ toolCallId: handoffCallId, childRunId: handoffChildRunId, childBotId: helperBotId, outcome: 'completed', summary: cutOffDsmlRequest }) },
    { seq: 6, runId: handoffParentRunId, type: 'tool.completed', createdAt: thread.lastActivityAt,
        data: JSON.stringify({ toolCallId: handoffCallId, outcome: 'completed', isError: false, preview: '', durationMs: 0 }) },
    { seq: 7, runId: handoffParentRunId, type: 'run.completed', createdAt: thread.lastActivityAt,
        data: JSON.stringify({ status: 'completed', reason: null, error: null, attempt: 1, usage: null }) },
];
const unusableMessages = [
    {
        id: '0196f1a0-0000-7000-8000-000000000201', threadId: thread.id, position: 1, role: 'user',
        parts: [{ kind: 'text', text: 'Show a DSML example.' }], createdAt: thread.lastActivityAt,
    },
    {
        id: '0196f1a0-0000-7000-8000-000000000202', threadId: thread.id, position: 2, role: 'assistant',
        parts: [{ kind: 'text', text: quotedDsmlSample }], createdAt: thread.lastActivityAt,
    },
    {
        id: '0196f1a0-0000-7000-8000-000000000203', threadId: thread.id, position: 3, role: 'user',
        parts: [{ kind: 'text', text: 'List the workspace files.' }], createdAt: thread.lastActivityAt,
    },
    {
        id: unusableReplyId, threadId: thread.id, position: 4, role: 'assistant', runId: handoffParentRunId,
        parts: [{ kind: 'text', text: rawDsmlEnvelope }], createdAt: thread.lastActivityAt,
    },
    {
        id: '0196f1a0-0000-7000-8000-00000000020c', threadId: thread.id, position: 5, role: 'assistant', runId: handoffParentRunId,
        parts: [{ kind: 'tool_call', toolCallId: handoffCallId, toolName: 'delegate', arguments: handoffArguments }],
        createdAt: thread.lastActivityAt,
    },
];
const searchMessages = Array.from({ length: 25 }, (_, index) => ({
    id: `0196f1a0-0000-7000-8000-${String(index + 101).padStart(12, '0')}`,
    threadId: thread.id,
    position: index + 1,
    role: index % 2 === 0 ? 'assistant' : 'user',
    parts: [{
        kind: 'text',
        text: index === 0
            ? 'The lighthouse keeper visits on Tuesdays.'
            : index === 24
                ? 'The lighthouse lamp was polished today.'
                : `Routine conversation filler message number ${index + 1} with enough words to fill vertical viewport space.`,
    }],
    createdAt: thread.lastActivityAt,
}));
// A conversation long enough to scroll, ending in three tool calls that all wait for a person. Two stay waiting
// while the first is answered, so the approval must not take the reader back to the start of the conversation.
const approvalRunId = '0196f1a0-0000-7000-8000-000000000031';
const approvalCallIds = [
    '0196f1a0-0000-7000-8000-000000000041',
    '0196f1a0-0000-7000-8000-000000000042',
    '0196f1a0-0000-7000-8000-000000000043',
];
const approvalMessages = [
    ...Array.from({ length: 8 }, (_, index) => [
        {
            id: `0196f1a0-0000-7000-8000-${String(index * 2 + 300).padStart(12, '0')}`,
            threadId: thread.id, position: index * 2 + 1, role: 'user',
            parts: [{ kind: 'text', text: `Sample setup question ${index + 1} about background work.` }],
            createdAt: thread.lastActivityAt,
        },
        {
            id: `0196f1a0-0000-7000-8000-${String(index * 2 + 301).padStart(12, '0')}`,
            threadId: thread.id, position: index * 2 + 2, role: 'assistant',
            parts: [{ kind: 'text', text: `Sample answer ${index + 1} with a few lines about keeping the work going after a restart and handling a repeated request once.` }],
            createdAt: thread.lastActivityAt,
        },
    ]).flat(),
    {
        id: '0196f1a0-0000-7000-8000-000000000032', threadId: thread.id, position: 17, role: 'user',
        parts: [{ kind: 'text', text: 'Design a background job service using the official documentation.' }],
        createdAt: thread.lastActivityAt,
    },
    {
        id: '0196f1a0-0000-7000-8000-000000000033', threadId: thread.id, position: 18, role: 'assistant', runId: approvalRunId,
        parts: [
            { kind: 'text', text: 'Let me check the documentation and the examples.' },
            ...approvalCallIds.map((id, index) => ({
                kind: 'tool_call', toolCallId: id, toolName: 'sandbox_run',
                arguments: JSON.stringify({ command: `sample check ${index + 1}` }),
            })),
        ],
        createdAt: thread.lastActivityAt,
    },
];
const approvalRun = {
    ...heldRun, id: approvalRunId, rootRunId: approvalRunId, status: 'waiting', statusReason: 'awaiting_approval', lastEventSeq: 7,
};
const approvalEvent = (seq, type, data) => ({
    seq, runId: approvalRunId, type, data: JSON.stringify(data), createdAt: '2026-11-18T00:00:01Z',
});
const approvalInitialEvents = [
    approvalEvent(1, 'run.started', { status: 'running', reason: null, error: null, attempt: 1, usage: null }),
    ...approvalCallIds.flatMap((id, index) => [
        approvalEvent(index * 2 + 2, 'tool.requested', {
            toolCallId: id, toolName: 'sandbox.run', title: 'Run a command',
            arguments: JSON.stringify({ command: `sample check ${index + 1}` }), effect: 'ask',
        }),
        approvalEvent(index * 2 + 3, 'tool.approval_requested', {
            toolCallId: id, requestId: `sample-request-${index + 1}`, callId: `sample-call-${index + 1}`, details: null,
        }),
    ]),
];
const takeoverCallId = '0196f1a0-0000-7000-8000-000000000044';
const takeoverPart = {
    kind: 'tool_call', toolCallId: takeoverCallId, toolName: 'computer_handover',
    arguments: JSON.stringify({ reason: 'Open the sample report and confirm its date.' }),
};
const takeoverMessage = {
    ...approvalMessages.at(-1), position: 1, runId: null, parts: [takeoverPart],
};
const cardPicture = {
    id: '0196f1a0-0000-7000-8000-000000000045', name: 'sample-chart.png',
    contentType: 'image/png', kind: 'image', size: 80, width: 96, height: 96,
    caption: 'Sample chart for the report.',
};
const cardText = {
    id: '0196f1a0-0000-7000-8000-000000000046',
    name: 'sample-quarterly-report-appendix-with-regional-totals-and-detailed-inventory-reconciliation-notes.txt',
    contentType: 'text/plain', kind: 'text', size: 128,
    preview: 'Sample report preview.', caption: 'Sample report notes.',
};
const wholeCardText = 'Sample report preview. The full report includes a sample reconciliation.';
const fileCardMessage = {
    ...takeoverMessage,
    parts: [cardPicture, cardText, sampleAudio].map(file => ({ kind: 'file', fileId: file.id, file })),
};
const delegationMessage = { ...unusableMessages.at(-1), position: 1 };
const delegationEvents = handoffToolEvents.map(event => event.type === 'delegation.completed'
    ? { ...event, data: JSON.stringify({ ...JSON.parse(event.data), summary: 'The sample folder contains the report.' }) }
    : event);
const outreachApprovalEvents = [
    ...approvalInitialEvents.slice(0, 3),
    approvalEvent(4, 'run.waiting', { status: 'waiting', reason: 'awaiting_approval', error: null, attempt: 1, usage: null }),
].map(event => ({
    ...event, runId: outreachRunId,
    data: event.seq === 2 || event.seq === 3
        ? JSON.stringify({ ...JSON.parse(event.data), toolCallId: outreachCallId }) : event.data,
}));
const outreachApprovalMessage = {
    ...approvalMessages.at(-1), threadId: outreachDraftThreadId, position: 1, runId: outreachRunId,
    parts: [
        { kind: 'text', text: 'Sample command awaiting approval.' },
        { ...approvalMessages.at(-1).parts[1], toolCallId: outreachCallId },
    ],
};
let approvalDecisions = [];
let approvalAnswerEvents = [];
const approvalStreams = new Set();
const sendApprovalEvents = (response, events) => {
    for (const event of events) {
        response.write(`id: ${event.seq}\ndata: ${JSON.stringify(event)}\n\n`);
    }
};

const usage = {
    botId, botName: bot.name, model: bot.model, own: { cost: 1.23, inputTokens: 120, outputTokens: 45 }, children: [],
};
const projectId = '0196f1a0-0000-7000-8000-000000000010';
const projectFileId = '0196f1a0-0000-7000-8000-0000000000f2';
const projectOutsideThreadId = '0196f1a0-0000-7000-8000-000000000007';
const projectCrew = [bot, helperBot, ...Array.from({ length: 30 }, (_, index) => ({
    ...bot, id: `0196f1a0-0000-7000-8000-0000000009${String(index).padStart(2, '0')}`,
    name: 'Sample support', handle: `support-${String(index).padStart(2, '0')}`,
}))];
const projectSummary = {
    id: projectId, name: 'Weekly', instructions: 'Ship the note.', description: 'Sample publication plan', botIds: [botId],
    createdAt: thread.lastActivityAt, updatedAt: thread.lastActivityAt,
};
const projectFile = {
    file: { id: projectFileId, name: 'brief.txt', contentType: 'text/plain', kind: 'text', size: 128 },
    projectId, uploadedAt: thread.lastActivityAt,
};
const projectOutsideThread = {
    id: projectOutsideThreadId, botId, title: 'Quarterly planning',
    isShared: false, lastActivityAt: thread.lastActivityAt, activeRunId: null, isMain: false, attention: null, projectId: null,
};
// The Tools section's sample tools: a built-in group of one that reads and one that writes, set read only, and a
// tool server's group whose tools are set one by one.
const editorTool = (id, name, title, sensitivity, grant, server) => ({
    toolId: `0196f1a0-0000-7000-8000-0000000007${id}`, name, title, description: 'Sample description.', source: server ? 'connection' : 'builtin',
    connectionId: server ? connectionId : null, connectionName: server ? 'Sample tools' : null, sensitivity, grant, ceiling: 'allow',
    ceilingBotName: null, state: 'available', alwaysAsks: false, needsReview: false, definitionHash: `sample-${id}`, reviewed: null,
});
const editorTools = [
    editorTool('01', 'time.now', 'Sample current time', 'read', 'allow', false),
    editorTool('02', 'files.write', 'Sample file writer', 'write', 'off', false),
    editorTool('03', 'sample_lookup', 'Sample lookup', 'write', 'ask', true),
    editorTool('04', 'sample_update', 'Sample update', 'write', 'off', true),
];
const cardFixture = JSON.parse(await fs.readFile(path.join(repository, 'tests/Drover.Presentation.Tests/Fixtures/agent-cards.messages.json'), 'utf8'));
// Reopened answers keep their original choices; the interaction scenes expand their own card fixtures below.
const quoteFixture = JSON.parse(await fs.readFile(path.join(repository,
    'tests/Drover.Presentation.Tests/Fixtures/card-answer-quotes.messages.json'), 'utf8')).map(message => ({
    ...message,
    threadId: thread.id,
    runPrincipalUserId: message.runPrincipalUserId ? person.userId : null,
}));
const replySources = [
    { id: '0196f1a0-0000-7000-8000-000000000801', threadId: thread.id, position: 1, role: 'user',
        authorUserId: person.userId, parts: [{ kind: 'text', text: 'Sample earlier question' }], createdAt: thread.lastActivityAt },
    { id: '0196f1a0-0000-7000-8000-000000000802', threadId: thread.id, position: 2, role: 'assistant',
        parts: [{ kind: 'text', text: 'Sample earlier answer' }], createdAt: thread.lastActivityAt },
];
const botReplyWithQuote = {
    id: '0196f1a0-0000-7000-8000-000000000803', threadId: thread.id, position: 3, role: 'assistant',
    parts: [{ kind: 'quote', quotedMessageId: replySources[0].id, author: person.displayName,
        quotedAuthorUserId: person.userId, text: replySources[0].parts[0].text },
    { kind: 'text', text: 'Sample bot reply with a quote' }], createdAt: thread.lastActivityAt,
};
let replyMessages = structuredClone([...replySources, botReplyWithQuote]);
const pickerCall = cardFixture[0].parts[2].toolCallId;
const quickReplyCall = cardFixture[0].parts[1].toolCallId;
const formCall = cardFixture[0].parts[3].toolCallId;
const formResult = cardFixture[1].parts.find(part => part.toolCallId === formCall);
const formCard = JSON.parse(formResult.result);
formCard.fields.push(
    { name: 'people', label: 'People', type: 'number', required: true, min: 2, max: 8 },
    { name: 'room', label: 'Room', type: 'choice', required: true, options: ['Small room', 'Large room'] },
    { name: 'remarks', label: 'Remarks', type: 'text', required: false },
);
formResult.result = JSON.stringify(formCard);
const longForm = {
    ...formCard,
    title: 'A sample form with 20 fields',
    fields: Array.from({ length: 20 }, (_, index) => ({
        name: `field${index + 1}`, label: `Field ${index + 1}`, type: 'text', required: true,
    })),
};
const pickerResult = cardFixture[1].parts.find(part => part.toolCallId === pickerCall);
const pickerCard = JSON.parse(pickerResult.result);
const firstPickerChoice = 'Sales';
const lastPickerChoice = 'Sample choice 100';
pickerCard.choices = [firstPickerChoice, ...Array.from({ length: 99 }, (_, index) => `Sample choice ${index + 2}`)];
pickerResult.result = JSON.stringify(pickerCard);
const checklistCall = cardFixture[0].parts[4].toolCallId;
const tableCall = cardFixture[0].parts[5].toolCallId;
const boardCall = cardFixture[0].parts[6].toolCallId;
const displayCalls = {
    'conversation-checklist': checklistCall,
    'conversation-table': tableCall,
    'conversation-board': boardCall,
    'conversation-unknown-card': boardCall,
};
const checklistResult = cardFixture[1].parts.find(part => part.toolCallId === checklistCall);
const checklist = JSON.parse(checklistResult.result);
checklist.items = Array.from({ length: 200 }, (_, index) => ({
    label: `Checklist item ${index + 1}`,
    state: ['done', 'doing', 'failed', 'to_do'][index % 4],
}));
checklistResult.result = JSON.stringify(checklist);
const tableResult = cardFixture[1].parts.find(part => part.toolCallId === tableCall);
const table = JSON.parse(tableResult.result);
table.columns.push('Product', 'Period', 'Region');
table.rows = Array.from({ length: 1000 }, (_, index) => [String(1000 - index), 'Sample goods', 'This week', 'North']);
tableResult.result = JSON.stringify(table);
const boardResult = cardFixture[1].parts.find(part => part.toolCallId === boardCall);
const board = JSON.parse(boardResult.result);
board.figures = [
    { value: '1,240', label: 'Orders', state: 'ok' }, { value: 'USD 18,300', label: 'Takings' },
    { value: '37', label: 'Returns' }, { value: '4', label: 'Late parcels', state: 'attention' },
];
board.states = [
    { label: 'Payments', state: 'ok' },
    { label: 'Sample international shipping backlog', state: 'attention' },
    { label: 'Sample warehouse inventory count', state: 'failed' },
];
board.rows = [{ label: 'Top product', value: 'Blue mug', link: 'https://shop.example/' }];
boardResult.result = JSON.stringify(board);
const unknownCard = JSON.stringify({ kind: 'future', title: 'Sample newer card', fallback: 'Read this fallback.' });
const cardConversation = (id, result) => cardFixture.slice(0, 2).map(message => ({
    ...message,
    threadId: thread.id,
    runPrincipalUserId: person.userId,
    parts: message.parts.filter(part => part.kind === 'text' || part.toolCallId === id)
        .map(part => result && part.kind === 'tool_result' ? { ...part, result } : part),
}));
const formValues = { day: '2026-12-12', people: '6', room: 'Outside' };
const formResponse = {
    ...cardFixture[2],
    threadId: thread.id,
    parts: [
        { kind: 'text', text: 'Submitted the sample form' },
        { kind: 'answer', answer: { toolCallId: formCall, values: formValues, otherFields: ['room'] } },
    ],
};
const formScenes = ['form', 'form-long', 'form-closed', 'form-read-only', 'form-answered-by-someone-else', 'form-answered-elsewhere']
    .map(state => `conversation-${state}`);
const headerNames = {
    'conversation-header-short': 'Hammer',
    'conversation-header-long': 'Hammerhallsamplebots',
};
const screens = [
    ['sign-in', '/sign-in', 'Sign in to DroverHand', 'Sign in'],
    ['account', '/setup', 'Set up DroverHand', 'Create your account'],
    ['connect-model', '/setup/model', 'Connect a model'],
    ['connect-model-few-kinds', '/setup/model', 'Connect a model'],
    ['connect-model-many-kinds', '/setup/model', 'Connect a model'],
    ['connect-model-kinds-failed', '/setup/model', 'Connect a model'],
    ...['waiting', 'code', 'cancelled', 'already-finishing', 'expired', 'paste', 'paste-refused'].map(state => [
        `model-sign-in-${state}`, '/setup/model', 'Connect a model',
    ]),
    ['meet-bot-empty', '/setup/bot', 'Create your first bot'],
    ['bots', '/bots', 'Crew'],
    ['bots-deep', '/bots', 'Crew'],
    ['bots-saved-picture', '/bots', 'Crew'],
    ['bot-editor', `/bots/${botId}`, 'Sample bot'],
    ['bot-editor-sandbox', `/bots/${botId}`, 'Sample bot'],
    ['bot-look-saved-picture', `/bots/${botId}?section=look`, 'Sample bot'],
    ['bot-editor-limits', `/bots/${botId}?section=limits`, 'Sample bot'],
    ['bot-editor-model-picker', `/bots/${botId}`, 'Sample bot'],
    ['bot-initiative', `/bots/${botId}/initiative`, 'Initiative for Sample bot'],
    ['sentence-rule', `/bots/${botId}?section=rules`, 'Sample bot'],
    ['sentence-rule-preview', `/bots/${botId}?section=rules`, 'Sample bot'],
    ['sentence-rule-unread', `/bots/${botId}?section=rules`, 'Sample bot'],
    ['sentence-rule-saved', `/bots/${botId}?section=rules`, 'Sample bot'],
    ['sentence-rule-applies', `/bots/${botId}?section=rules`, 'Sample bot'],
    ['sentence-rule-passes', `/bots/${botId}?section=rules`, 'Sample bot'],
    ['sentence-rule-unsure', `/bots/${botId}?section=rules`, 'Sample bot'],
    ['sentence-rule-no-model', `/bots/${botId}?section=rules`, 'Sample bot'],
    ['sentence-rule-off', `/bots/${botId}?section=rules`, 'Sample bot'],
    ['sentence-rule-reply', `/bots/${botId}?section=rules`, 'Sample bot'],
    ...['ready', 'chooser', 'missing', 'blocked'].map(state => [
        `bot-look-${state}`, `/bots/${botId}?section=look`, 'Sample bot',
    ]),
    ['bot-editor-tools', `/bots/${botId}`, 'Sample bot'],
    ['bot-editor-approvals', `/bots/${botId}`, 'Sample bot'],
    ['bot-editor-space-adds', `/bots/${botId}`, 'Sample bot'],
    // The member's view first: the owner's view starts the app afresh, so the scenes after it are an owner's again.
    ['instructions-member', '/instructions', 'Instructions'],
    ['instructions', '/instructions', 'Instructions'],
    ['rules-member', '/rules', 'Rules'],
    ['rules', '/rules', 'Rules'],
    // The new-bot scene below steps back to the scene before it, so these come before the approvals scenes.
    ['bot-defaults-member', '/bot-defaults', 'Bot defaults'],
    ['bot-defaults', '/bot-defaults', 'Bot defaults'],
    ['bot-defaults-apply', '/bot-defaults', 'Bot defaults'],
    ['bot-defaults-lock', '/bot-defaults', 'Bot defaults'],
    ['bot-editor-defaults', `/bots/${botId}?section=memory`, 'Sample bot'],
    ['bot-new-defaults', '/bots/new', 'New bot'],
    ['approvals-member', '/approvals', 'Approvals'],
    ['approvals', '/approvals', 'Approvals'],
    ['routines-member', '/routines', 'Routines'],
    ['routines-empty', '/routines', 'Routines'],
    ['routines-failed', '/routines', 'Routines'],
    ['routines', '/routines', 'Routines'],
    ['computers-empty', '/computers', 'Computers'],
    ['computers-loading', '/computers', 'Computers'],
    ['computers-failed', '/computers', 'Computers'],
    ['computers', '/computers', 'Computers'],
    ['computers-adding', '/computers', 'Computers'],
    ['computers-bots', '/computers', 'Computers'],
    ['computers-browser-bots', '/computers', 'Computers'],
    ['computers-expired', '/computers', 'Computers'],
    ['bot-new', '/bots/new', 'New bot'],
    ['sandbox-terminal', `/bots/${botId}/sandbox?tab=terminal`, "Sample bot's sandbox"],
    ['sandbox-paused', `/bots/${botId}/sandbox`, "Sample bot's sandbox"],
    ['conversation', `/talk/${botId}`, 'Sample bot'],
    ...Object.entries(headerNames).map(([scene, name]) => [scene, `/talk/${botId}`, name]),
    ['conversation-panels', `/talk/${botId}`, 'Sample bot'],
    ['conversation-preferences', `/talk/${botId}`, 'Sample bot'],
    ['conversation-jump', `/talk/${botId}`, 'Sample bot'],
    ['conversation-approval', `/talk/${botId}`, 'Sample bot'],
    ...sharedCardScenes.slice(1).map(name => [name, `/talk/${botId}`, 'Sample bot']),
    ['conversation-picker', `/talk/${botId}`, 'Sample bot'],
    ...formScenes.map(name => [name, `/talk/${botId}`, 'Sample bot']),
    ...Object.keys(displayCalls).map(name => [name, `/talk/${botId}`, 'Sample bot']),
    ['conversation-picker-answered-elsewhere', `/talk/${botId}`, 'Sample bot'],
    ['conversation-quick-replies', `/talk/${botId}`, 'Sample bot'],
    ['conversation-reactions', `/talk/${botId}`, 'Sample bot'],
    ['conversation-outreach', `/talk/${botId}`, 'Sample bot'],
    ['conversation-reply', `/talk/${botId}`, 'Sample bot'],
    ['conversation-card-answer-quote', `/talk/${botId}`, 'Sample bot'],
    ['conversation-load-failed', `/talk/${botId}`, 'Sample bot'],
    ['share-empty', '/share', 'Share to DroverHand'],
    ['model-catalog', '/models', 'Model connections'],
    ['models', '/models', 'Model connections'],
    ['rule-checks-loading', '/models?sample=loading', 'Model connections'],
    ['rule-checks-member', '/models?sample=member', 'Model connections'],
    ['rule-checks-off', '/models?sample=off', 'Model connections'],
    ['status', '/status', 'Status'],
    ['tools-empty', '/tools', 'Tool connections'],
    ['tools', '/tools', 'Tool connections'],
    ['tools-add', '/tools', 'Tool connections'],
    ['tools-review', '/tools', 'Tool connections'],
    ['phone', '/tools/phone', 'Phone'],
    ['phone-connected', '/tools/phone', 'Phone'],
    ['phone-off', '/tools/phone', 'Phone'],
    ['usage-empty', '/usage', 'Usage'],
    ['usage', '/usage?period=30d', 'Usage'],
    ['extensions-empty', '/extensions', 'Extensions'],
    ['extensions', '/extensions', 'Extensions'],
];
// A sample installed extension, as the server lists one: a tool server not yet connected, a theme, and a rule.
const sampleExtension = {
    id: '0196f1a0-0000-7000-8000-0000000000e1',
    packageId: 'sample.studio',
    name: 'Sample studio',
    description: 'Sample description',
    installedAt: '2026-01-01T00:00:00Z',
    connection: {
        name: 'Sample helpdesk', url: 'https://tools.example.test/mcp', host: 'tools.example.test', auth: 'none', headerName: null,
        isLocal: false, available: true, dependsOnSettings: false, asksForHeader: false,
        connectionId: null, status: null, problem: null,
        tools: [{ name: 'lookup', why: 'Sample reason.', toolId: null }],
    },
    parts: {
        settings: [],
        themes: [{ id: 'sample-dusk', name: 'Sample dusk', intent: 'A sample look.' }],
        rules: [{
            name: 'Sample: ask before writing', enabled: true, checkpoint: 'before_tool', effect: 'ask',
            conditions: [{ kind: 'tool_kind', toolKinds: ['write'] }], position: null,
        }],
    },
    filledSettings: {},
};
const nativeProjectScreens = [
    ['projects-empty', '/projects', 'Projects', 'Projects'],
    ['projects-failed', '/projects', 'Projects', 'Projects'],
    ['projects', '/projects', 'Projects', 'Projects'],
    ['project-loading', `/projects/${projectId}`, 'Project', 'Project'],
    ['project-failed', `/projects/${projectId}`, 'Project', 'DroverHand could not load the project'],
    ['project-missing', `/projects/${projectId}`, 'Project', 'Project not found'],
    ['project', `/projects/${projectId}`, 'Project', 'Weekly'],
    // The Voice page, with nothing connected and with a model for each of its three rows. The next fresh runtime
    // discards these options. scripts/check-native-voice.mjs exercises voice itself.
    ['voice-nothing', '/voice', 'Voice', 'Voice'],
    ['voice', '/voice?rows=shown', 'Voice', 'Voice'],
    ['project-team', `/projects/${projectId}`, 'Project', 'Weekly'],
    ['project-member', `/projects/${projectId}`, 'Project', 'Weekly'],
    ['git-setup', '/git', 'Git'],
    ['not-found', '/sample-missing-page', 'Not found'],
    ['appearance', '/bots', 'Crew'],
];
const errors = [];
try {
    await fs.mkdir(pictures, { recursive: true });
    for (const theme of ['dark', 'light']) {
        for (const width of [1280, 360]) {
            const context = await browser.newContext({ viewport: { width, height: 1000 }, reducedMotion: 'reduce', serviceWorkers: 'block' });
            await context.route('https://auth.example.test/**', route => route.fulfill({
                contentType: 'text/html',
                body: '<!DOCTYPE html><title>Sample sign-in</title>',
            }));
            await context.addInitScript(theme => {
                if (window === window.top && !localStorage.getItem('drover.theme')) {
                    localStorage.setItem('drover.theme', theme);
                }
            }, theme);
            const page = await context.newPage();
            let talkingAvatarConnected = false;
            let sandboxState = 'paused';
            let releaseAvatarSettings;
            const avatarSettingsReady = new Promise(resolve => { releaseAvatarSettings = resolve; });

            page.on('pageerror', error => {
                if (String(error).includes("Failed to read the 'serviceWorker' property from 'Navigator'")
                    || String(error).includes("Failed to read the 'localStorage' property from 'Window'")) {
                    return;
                }
                errors.push(String(error));
            });
            const decisionPath = `/api/spaces/${spaceId}/decision-model`;
            const decisionKinds = [
                { kind: 'typesafe', displayName: 'TypeSafe', keyRule: 'required', addressRule: 'fixed', defaultModel: 'jev-latest' },
                { kind: 'cloudflare_workers_ai', displayName: 'Cloudflare Workers AI', keyRule: 'required', addressRule: 'account',
                    defaultModel: 'clef-flash', modelChoices: ['clef-flash', 'clef'], keyLabel: 'API token' },
            ];
            const readyDecision = { kind: 'typesafe', displayName: 'TypeSafe', model: 'jev-latest', hasKey: true,
                status: 'ready', testedAt: '2026-11-28T14:05:00Z' };
            let decisionConnection = null;
            let fastComputerUse = false;
            let decisionTests = 0;
            let finishDecisionTest;
            const decisionTestGate = new Promise(resolve => { finishDecisionTest = resolve; });
            let externalPreviewRequests = 0;
            previewApiRequests.length = 0;
            unsettledRequests.clear();
            page.on('request', request => {
                previewApiRequests.push({ method: request.method(), path: new URL(request.url()).pathname });
                unsettledRequests.add(request);
            });
            page.on('requestfinished', request => unsettledRequests.delete(request));
            page.on('requestfailed', request => unsettledRequests.delete(request));
            await page.route('https://preview-image.example.test/**', async route => {
                externalPreviewRequests++;
                await route.abort();
            });
            let previewRequests = 0;
            let retryPictureRequests = 0;
            let exhaustedPictureRequests = 0;
            let concurrentPictureRequests = 0;
            let activeConcurrentPictureRequests = 0;
            let maxConcurrentPictureRequests = 0;
            const heldConcurrentPictures = [];
            // The file card in the conversation and in the Files panel reads the same preview path as the panel's
            // Preview toggle, so the answer is chosen by the step under test, not by the order of the requests.
            let panelPreviewBroken = false;
            let completePreview;
            const previewGate = new Promise(resolve => { completePreview = resolve; });
            let conversationLoadRequests = 0;
            let unusableRegenerateRequests = 0;
            page.on('console', message => {
                if (message.type() !== 'error') { return; }
                if (message.location().url.startsWith(previewOrigin)) { return; }
                // The paste check makes one file fail to read on purpose; the app logs that, as it should.
                if (current === 'conversation'
                    && message.text().includes('A file the browser handed over with a paste could not be read')) {
                    return;
                }
                if (current === 'conversation' && previewRequests === 5
                    && message.location().url.endsWith(`/files/${sampleFile.id}/native-preview`)
                    && message.text().includes('net::ERR_FAILED')) {
                    return;
                }
                if (current === 'sign-in' && (
                    (message.location().url === `${origin}/api/session` && message.text().includes('401 (Unauthorized)'))
                    || (message.location().url === `${origin}/api/setup` && message.text().includes('404 (Not Found)'))
                )) {
                    return;
                } else if ((current === 'projects-failed' || current === 'project-loading' || current === 'project-failed')
                    && (message.location().url === `${origin}/api/spaces/${spaceId}/projects`
                        || message.location().url === `${origin}/api/spaces/${spaceId}/projects/${projectId}`)
                    && message.text().includes('503 (Service Unavailable)')) {
                    return;
                } else if (current === 'side-chat-actions'
                    && message.location().url === `${origin}/api/spaces/${spaceId}/bots/${botId}/side-chats`
                    && message.text().includes('503 (Service Unavailable)')) {
                    return;
                } else if (current === 'connect-model-kinds-failed'
                    && message.location().url === `${origin}/api/model-provider-kinds`
                    && message.text().includes('503 (Service Unavailable)')) {
                    // The read of the kinds fails on purpose, so the failed state can be checked.
                    return;
                } else if (current === 'model-sign-in-already-finishing'
                    && message.location().url.endsWith(`/model-connections/sign-in/${modelSignInAttemptId}`)
                    && message.text().includes('409 (Conflict)')) {
                    return;
                } else if (current === 'model-sign-in-paste-refused'
                    && message.location().url.endsWith(`/model-connections/sign-in/${modelSignInAttemptId}/finish`)
                    && message.text().includes('400 (Bad Request)')) {
                    return;
                } else if (current === 'voice'
                    && message.location().url === `${origin}/api/spaces/${spaceId}/voice/talking-avatar/key`
                    && message.text().includes('400 (Bad Request)')) {
                    // This scene uses a rejected sample key before connecting.
                    return;
                } else if (current === 'project-missing'
                    && message.location().url === `${origin}/api/spaces/${spaceId}/projects/${projectId}`
                    && message.text().includes('404 (Not Found)')) {
                    return;
                } else if (current === 'conversation-load-failed'
                    && message.location().url.startsWith(`${origin}/api/spaces/${spaceId}/threads/${thread.id}/messages/page?`)
                    && message.text().includes('500 (Internal Server Error)')) {
                    // The first read of this scene fails on purpose, so the retry state can be checked.
                    return;
                } else if (current === 'conversation-status' && pickerMode === 'failed'
                    && message.location().url.endsWith(`/threads/${thread.id}/models?allConnections=true`)
                    && message.text().includes('500 (Internal Server Error)')) {
                    // The models of this scene fail on purpose, so the failed state and its retry can be checked.
                    return;
                } else if (current === 'conversation-reactions'
                    && /\/threads\/[^/]+\/messages\/[^/]+\/reactions\/question$/.test(message.location().url)
                    && message.text().includes('500 (Internal Server Error)')) {
                    // The reaction save fails on purpose, so the rollback and its toast can be checked.
                    return;
                } else if (message.location().url === `${origin}/api/spaces/${spaceId}/threads/${thread.id}/messages`
                    && ((['conversation-picker-answered-elsewhere', 'conversation-form-answered-elsewhere'].includes(current)
                        && message.text().includes('409 (Conflict)'))
                        || (current === 'conversation-form' && message.text().includes('500 (Internal Server Error)')))) {
                    return;
                } else if ((current === 'routine-zones-failed' || current === 'routines-failed')
                    && message.text().includes('500 (Internal Server Error)')
                    && /\/(time-zones|schedules(\/check|\/mine|\/page)?)$/.test(new URL(message.location().url).pathname)) {
                    // The zone list, the time check and the list of routines fail on purpose, so their failed states can be checked.
                    return;
                } else if (current === 'computers-failed'
                    && message.text().includes('503 (Service Unavailable)')
                    && new URL(message.location().url).pathname === `/api/spaces/${spaceId}/connectors`) {
                    // The computers list fails on purpose, so the failed state and its Try again action can be checked.
                    return;
                } else { errors.push(`${message.location().url}: ${message.text()}`); }
            });
            // The account already keeps the look this device runs, as a second device would find it.
            let accountAppearance = { themeId: 'daybreak', mode: theme, accent: 'theme' };
            let current;
            let releaseRoutinesPage;
            const routinesPageReady = new Promise(resolve => { releaseRoutinesPage = resolve; });
            let cardAnsweredElsewhere = false;
            let formRefusal;
            let reactionState = new Map();
            let reactionFailed = false;
            let outreachAnswers = [];
            let outreachStored = new Map();
            let heldRoute;
            let botCreates = 0;
            let computerBotsSaved = [];
            let acceptsBotRequests;
            let chosenConversationModel = null;
            let chosenConversationConnection = null;
            let chosenConversationEffort = null;
            let chosenConversationWebSearch = null;
            let pickerMode = 'normal';
            let modelChoiceRequests = [];
            let modelFavoriteRequests = [];
            let definitionSaves = [];
            let savedModel = {};
            const pickerFixture = {
                choices: () => modelChoiceRequests,
                favorites: () => modelFavoriteRequests,
                saves: () => definitionSaves,
                mode: value => { pickerMode = value; },
            };
            // What the conversation says about its model: every model on every connection and the ones to sign in to.
            const conversationChoice = () => ({
                botModel: bot.model, botModelName: 'Sample default', chosen: chosenConversationModel,
                models: pickerMode === 'empty' ? [] : conversationModels, botModelConnectionId: connectionId,
                chosenConnectionId: chosenConversationConnection, reasoningEffort: chosenConversationEffort,
                webSearch: chosenConversationWebSearch, botReasoningEffort: 'medium', botWebSearch: 'off',
                unavailable: pickerMode === 'normal' ? unavailableConnections : [],
            });
            let modelSignInCancels = 0;
            let modelSignInFinishes = 0;
            // The files the conversation uploaded, in order, by name and bytes: each pasted or dropped file adds one.
            const uploadedFiles = [];
            let projectMoved = false;
            // Rule requests seen while a scene is saving one, so a missed note can say whether the save was sent.
            const rulesSeen = [];
            let previewFrameRequests = [];
            let revokedPreviewGrants = [];
            let externalBeaconRequests = 0;
            await page.route('https://evil.example.test/**', async route => {
                externalBeaconRequests++;
                await route.abort();
            });
            await page.route(`${previewOrigin}/**`, async route => {
                const requestUrl = new URL(route.request().url());
                previewFrameRequests.push({
                    url: requestUrl.pathname + requestUrl.search,
                    cookie: route.request().headers()['cookie'] ?? '',
                    referer: route.request().headers()['referer'] ?? '',
                });
                await route.fulfill({
                    status: 200,
                    contentType: 'text/html; charset=utf-8',
                    headers: {
                        'Content-Security-Policy': `${previewBasePolicy}; frame-ancestors ${origin}`,
                        'Cross-Origin-Resource-Policy': 'cross-origin',
                        'Referrer-Policy': 'no-referrer',
                        'X-Content-Type-Options': 'nosniff',
                        'Cache-Control': 'no-store',
                    },
                    body: '<!DOCTYPE html><html><body><h1 id="preview-heading">Quarterly report</h1><script>window.__ran = true; parent.document.title = "pwned"; fetch("https://evil.example.test/script");</script><img src="https://evil.example.test/beacon.png" onerror="window.__ran = true"></body></html>',
                });
            });
            const sampleNote = {
                id: '0196f1a0-0000-7000-8000-0000000000ac',
                text: 'Sample review starts on Monday.',
                writtenBy: 'person',
                changedAt: thread.lastActivityAt,
            };
            let memoryNotePresent = true;
            let sideChatDeleted = false;
            let sideChatReads = 0;
            let finishSideChatRead;
            const sideChatReadGate = new Promise(resolve => { finishSideChatRead = resolve; });
            let finishOlderSideChatRead;
            const olderSideChatReadGate = new Promise(resolve => { finishOlderSideChatRead = resolve; });
            await page.route('**/api/**', async route => {
                const method = route.request().method();
                // A page of a conversation is the conversation's messages, all on one page.
                const requested = new URL(route.request().url()).pathname;
                const pagedMessages = method === 'GET' && requested.endsWith('/messages/page');
                const address = pagedMessages ? requested.slice(0, -'/page'.length) : requested;
                // The header scenes show the talk screen for the one sample bot under a short or a long name.
                const headerBot = Object.hasOwn(headerNames, current)
                    ? { ...bot, name: headerNames[current], avatar: { liveFace: true } }
                    : null;
                let body;
                if (address.includes('/rules')) {
                    rulesSeen.push(`${method} ${address}`);
                }
                if (address === '/api/session' && current === 'sign-in') { await route.fulfill({ status: 401 }); return; }
                if (address === '/api/session') {
                    body = (current === 'project-member' || current === 'rule-checks-member' || current === 'instructions-member'
                        || current === 'rules-member' || current === 'approvals-member'
                        || current === 'routines-member' || current === 'bot-defaults-member')
                        ? { ...person, spaces: [{ ...person.spaces[0], role: 'member' }] }
                        : person;
                }
                else if (address === '/api/antiforgery') {
                    await route.fulfill({ status: 204, headers: { 'Set-Cookie': 'XSRF-TOKEN=sample; Path=/; SameSite=Strict' } });
                    return;
                }
                else if (address === '/api/setup' && current === 'sign-in') { await route.fulfill({ status: 404 }); return; }
                else if (address === '/api/setup') { body = { requiresCode: true }; }
                else if (address === '/api/account/appearance' && method === 'GET') { body = accountAppearance; }
                else if (address === '/api/account/appearance' && method === 'PUT') {
                    accountAppearance = route.request().postDataJSON();
                    await route.fulfill({ status: 204 });
                    return;
                }
                // The instructions every bot reads: the space's blocks, read by the bot editor too, and the person's style.
                else if (address === `/api/spaces/${spaceId}/instructions`) { body = spaceInstructions; }
                else if (address === `/api/spaces/${spaceId}/approvals` && method === 'GET') { body = spaceApprovals; }
                else if (address === `/api/spaces/${spaceId}/connectors` && method === 'GET') {
                    if (current === 'computers-loading') { heldRoute = route; return; }
                    if (current === 'computers-failed') {
                        await route.fulfill({ status: 503, json: { title: 'Sample server could not be reached.', status: 503 } });
                        return;
                    }
                    if (current === 'computers-empty') {
                        body = [];
                    } else {
                        const nowMs = Date.now();
                        body = [
                            {
                                id: '0196f1a0-0000-7000-8000-000000000c01',
                                name: 'Sample laptop',
                                platform: 'macos',
                                version: '1.0.0',
                                folders: [
                                    { name: 'sample-site', path: '~/projects/sample-site' },
                                    { name: 'sample-docs', path: '~/projects/sample-docs' },
                                ],
                                agents: [],
                                allowRoutines: true,
                                allowShared: false,
                                connected: true,
                                lastSeenAt: new Date(nowMs - 15 * 1000).toISOString(),
                                pairedAt: new Date(nowMs - 24 * 60 * 60 * 1000).toISOString(),
                            },
                            {
                                id: '0196f1a0-0000-7000-8000-000000000c02',
                                name: 'Sample desktop',
                                platform: 'linux',
                                version: '1.0.0',
                                folders: [
                                    { name: 'sample-work', path: '/home/sample/work' },
                                ],
                                agents: [],
                                allowRoutines: false,
                                allowShared: true,
                                connected: false,
                                lastSeenAt: new Date(nowMs - 2 * 60 * 60 * 1000).toISOString(),
                                pairedAt: new Date(nowMs - 48 * 60 * 60 * 1000).toISOString(),
                                onlyChosenBots: true,
                                chosenBots: [{ id: botId, name: bot.name }],
                            },
                            {
                                id: '0196f1a0-0000-7000-8000-000000000c03',
                                name: 'Sample phone',
                                platform: 'android',
                                version: '1.0.0',
                                folders: [],
                                agents: [],
                                allowRoutines: false,
                                allowShared: false,
                                connected: true,
                                lastSeenAt: new Date(nowMs - 10 * 1000).toISOString(),
                                pairedAt: new Date(nowMs - 2 * 60 * 60 * 1000).toISOString(),
                                screen: { width: 1080, height: 2400, platform: 'android' },
                            },
                            {
                                id: '0196f1a0-0000-7000-8000-000000000c04',
                                name: 'Sample browser',
                                platform: 'chromium',
                                version: '1.0.0',
                                folders: [],
                                agents: [],
                                allowRoutines: false,
                                allowShared: false,
                                connected: true,
                                lastSeenAt: new Date(nowMs - 5 * 1000).toISOString(),
                                pairedAt: new Date(nowMs - 60 * 60 * 1000).toISOString(),
                            },
                        ];
                    }
                }
                else if (address === `/api/spaces/${spaceId}/connectors/pairing` && method === 'POST') {
                    const expiresAt = current === 'computers-expired'
                        ? '2020-01-01T00:00:00.000Z'
                        : new Date(Date.now() + 10 * 60 * 1000).toISOString();
                    await route.fulfill({
                        status: 201,
                        json: {
                            connectorId: '0196f1a0-0000-7000-8000-000000000c03',
                            code: 'SAMP-LE12-CODE',
                            expiresAt,
                        },
                    });
                    return;
                }
                else if (address.startsWith(`/api/spaces/${spaceId}/connectors/`) && address.endsWith('/bots') && method === 'PUT') {
                    computerBotsSaved.push(route.request().postDataJSON());
                    await route.fulfill({ status: 200, json: { id: address.split('/').at(-2), name: 'Sample laptop', platform: 'macos', folders: [], agents: [], allowRoutines: false, allowShared: false, connected: true, pairedAt: new Date().toISOString(), onlyChosenBots: true, chosenBots: [] } });
                    return;
                }
                else if (address.startsWith(`/api/spaces/${spaceId}/connectors/`) && method === 'DELETE') {
                    await route.fulfill({ status: 204 });
                    return;
                }
                // Every space has defaults. Outside their own scenes they are the server's first ones, which the sample bot has.
                else if (address === `/api/spaces/${spaceId}/bot-defaults` && method === 'GET') {
                    body = current.startsWith('bot-defaults') || current === 'bot-editor-defaults' || current === 'bot-new-defaults'
                        ? spaceBotDefaults
                        : firstBotDefaults;
                }
                else if (address === `/api/spaces/${spaceId}/bot-defaults/apply/memory` && method === 'GET') { body = botDefaultsMemoryList; }
                else if (address === `/api/spaces/${spaceId}/bot-defaults/preview` && method === 'POST') { body = botDefaultsLockList; }
                else if (address === '/api/account/style' && method === 'GET') { body = outputStyle; }
                else if (address === '/api/account/style' && method === 'PUT') {
                    await route.fulfill({ status: 204 });
                    return;
                }
                // Only the Voice and chat header scenes offer voice so other layouts keep their usual controls.
                else if (address.endsWith('/voice/options')) {
                    const offersVoice = current === 'voice' || headerBot !== null;
                    const none = { sources: [], selected: null };
                    const filled = (model, voice = null) => ({
                        sources: [{ connectionId, connectionName: 'Sample connection', model, isServer: false, isPrivateAddress: false }],
                        selected: { connectionId, connectionName: 'Sample connection', model, voice, isServer: false, isPrivateAddress: false, automatic: true },
                    });
                    body = {
                        listen: offersVoice ? filled('sample-whisper') : none,
                        speak: offersVoice ? filled('sample-tts', 'sample-voice') : none,
                        live: offersVoice ? filled('sample-realtime', 'sample-voice') : none,
                        limits: { maxRecordingBytes: 26214400, maxReadAloudCharacters: 4000, maxCallMinutes: null },
                    };
                }
                else if (address.endsWith('/voice/voices') && current === 'voice') { body = [{ id: 'sample-voice', name: 'Sample voice' }]; }
                else if (address === '/api/model-provider-kinds' && current === 'connect-model-kinds-failed') {
                    await route.fulfill({ status: 503, json: { title: 'Sample: the server is unavailable.', status: 503 } });
                    return;
                }
                else if (address === '/api/model-provider-kinds') {
                    body = current.startsWith('model-sign-in-') ? [signInKind]
                        : current === 'connect-model-few-kinds' ? fewProviderKinds
                            : current === 'connect-model-many-kinds' ? manyProviderKinds : providerKinds;
                }
                else if (address.endsWith('/model-connections/sign-in') && method === 'POST') {
                    const wait = current === 'model-sign-in-waiting' ? 'return'
                        : current.includes('paste') ? 'paste' : 'poll';
                    body = {
                        attemptId: modelSignInAttemptId,
                        address: wait === 'poll' ? 'https://auth.example.test/device'
                            : 'https://auth.example.test/authorize?state=sample',
                        wait,
                        code: wait === 'poll' ? 'WXYZ-1234' : null,
                    };
                }
                else if (address.endsWith(`/model-connections/sign-in/${modelSignInAttemptId}/finish`)) {
                    modelSignInFinishes++;
                    await route.fulfill({
                        status: 400,
                        json: { title: 'The pasted code was refused.', status: 400 },
                    });
                    return;
                }
                else if (address.endsWith(`/model-connections/sign-in/${modelSignInAttemptId}`)
                    && method === 'DELETE') {
                    modelSignInCancels++;
                    if (current === 'model-sign-in-already-finishing') {
                        await route.fulfill({
                            status: 409,
                            json: {
                                title: 'This sign-in already ended or is finishing. Check Models for the result.',
                                status: 409,
                            },
                        });
                    } else {
                        await route.fulfill({ status: 204 });
                    }
                    return;
                }
                else if (address.endsWith(`/model-connections/sign-in/${modelSignInAttemptId}`)) {
                    body = current === 'model-sign-in-expired'
                        ? { status: 'expired', connection: null, problem: null }
                        : { status: 'waiting', connection: null, problem: null };
                }
                else if (address === decisionPath) {
                    if (current === 'rule-checks-loading') { heldRoute = route; return; }
                    if (method === 'DELETE') {
                        decisionConnection = null;
                        await route.fulfill({ status: 204 });
                        return;
                    }
                    if (method === 'PUT') {
                        decisionConnection = { ...readyDecision, status: 'pending', testedAt: null };
                        body = decisionConnection;
                    } else {
                        body = { connection: current === 'rule-checks-member' ? readyDecision : decisionConnection,
                            judgedRules: 2, kinds: decisionKinds, judgedRulesAllowed: current !== 'rule-checks-off',
                            fastComputerUse, fastComputerUseAllowed: current !== 'rule-checks-off' };
                    }
                }
                else if (address === `${decisionPath}/fast-computer-use` && method === 'PUT') {
                    fastComputerUse = route.request().postDataJSON().enabled;
                    body = { enabled: fastComputerUse };
                }
                else if (address === `${decisionPath}/test`) {
                    if (++decisionTests === 1) {
                        await decisionTestGate;
                        const message = 'The sample provider refused the key. Check the key and try again.';
                        decisionConnection = { ...readyDecision, status: 'failed', lastError: message };
                        body = { succeeded: false, failure: 'invalid_key', message, connection: decisionConnection };
                    } else {
                        decisionConnection = readyDecision;
                        body = { succeeded: true, message: 'Connected. Answered in 37 ms.', connection: decisionConnection };
                    }
                }
                else if (address === `${decisionPath}/key`) {
                    decisionConnection = { ...readyDecision, status: 'pending', testedAt: null };
                    body = decisionConnection;
                }
                else if (current === 'model-catalog' && method === 'DELETE'
                    && address.endsWith(`/model-connections/${connectionId}`)) {
                    await route.fulfill({ status: 204 });
                    return;
                }
                else if (address.endsWith('/model-connections')) {
                    body = current === 'meet-bot-empty' ? []
                        : current === 'bot-editor-model-picker'
                            ? [connection, { ...connection, id: fastConnectionId, name: secondConnectionName },
                                { ...connection, id: largeConnectionId, name: thirdConnectionName }]
                            : [connection];
                }
                else if ([connectionId, fastConnectionId, largeConnectionId].some(id => address.endsWith(`/model-connections/${id}/models`))) {
                    const id = [connectionId, fastConnectionId, largeConnectionId].find(known => address.endsWith(`/model-connections/${known}/models`));
                    body = current === 'model-catalog' ? catalogOf(fastConnectionId).map((entry, index) => index ? entry : {
                        ...entry, displayName: longModelName, state: 'missing',
                        capabilities: { ...entry.capabilities, vision: true },
                    }) : current === 'bot-editor-model-picker' ? catalogOf(id) : [];
                }
                else if (address.endsWith('/bots') && route.request().method() === 'POST') {
                    botCreates++;
                    await route.fulfill({ status: 201, json: bot });
                    return;
                }
                else if (address.endsWith('/bots')) {
                    body = current === 'project-team' ? projectCrew
                        : current === 'meet-bot-empty' ? []
                        : current === 'bots-deep' ? sampleBranch
                        : current === 'bots-saved-picture' ? [{ ...bot, avatar: savedAvatar }]
                        : ['conversation-unusable-tool-request', 'conversation-delegation', 'computers-bots', 'computers-browser-bots'].includes(current) ? [bot, helperBot]
                        : headerBot ? [headerBot] : [bot];
                }
                else if (address.endsWith(`/bots/${botId}`)) { body = headerBot ?? bot; }
                else if (address.endsWith(`/bots/${botId}/initiative`)) {
                    // The card hides briefs from previous days. A run can cross midnight between scenes.
                    body = { ...initiative, lastBriefAt: new Date().toISOString() };
                }
                else if (address.endsWith('/voice/talking-avatar') && method === 'GET') {
                    await avatarSettingsReady;
                    body = { available: true, connected: talkingAvatarConnected };
                }
                else if (address.endsWith('/voice/talking-avatar/key')) {
                    if (method === 'PUT' && route.request().postDataJSON().apiKey !== 'sample-accepted-avatar-key') {
                        await route.fulfill({ status: 400, json: { title: 'Talking Avatar rejected the API key. Check it in your Talking Avatar account.' } });
                        return;
                    }
                    talkingAvatarConnected = method === 'PUT';
                    body = { available: true, connected: talkingAvatarConnected };
                }
                else if (address.endsWith('/voice/simli/faces')) {
                    body = [{ id: '0196f1a0-0000-7000-8000-0000000000c5', name: 'Sample face' }];
                }
                else if (address.endsWith('/look/options')) {
                    const hasImageModel = current !== 'bot-look-missing' && current !== 'bot-look-blocked';
                    body = {
                        generationAllowed: current !== 'bot-look-blocked', hasImageModel,
                        maxOptions: 4, maxFileBytes: 25 * 1024 * 1024,
                        imageModels: hasImageModel ? [
                            { connectionId, model: 'sample-picture-one', displayName: 'Sample picture one', connectionName: 'Sample connection' },
                            { connectionId, model: 'sample-picture-two', displayName: 'Sample picture two', connectionName: 'Sample connection' },
                        ] : [],
                        providers: [{ kind: 'venice', displayName: 'Venice' }],
                    };
                }
                else if (address.endsWith(`/bots/${botId}/definition`)) {
                    if (method === 'PUT') {
                        const saved = route.request().postDataJSON();
                        definitionSaves.push(saved);
                        acceptsBotRequests = saved.acceptsBotRequests;
                        if (current === 'bot-editor-model-picker') {
                            savedModel = { modelConnectionId: saved.modelConnectionId, model: saved.model, modelSettings: saved.modelSettings };
                        }
                    }
                    // The editor reads the model it saved back, so it is clean once saved and leaving it asks nothing.
                    body = { ...botDetail, acceptsBotRequests, ...(current === 'bot-editor-model-picker' ? savedModel : {}) };
                    if (headerBot) {
                        body.name = headerBot.name;
                        body.avatar = headerBot.avatar;
                    }
                    if (current === 'bot-editor-sandbox') {
                        body.sandboxPolicy = 'private';
                        body.sandboxSettings = { ...botDetail.sandboxSettings, desktop: true };
                    }
                    if (current === 'bot-look-saved-picture') {
                        body.avatar = savedAvatar;
                    }
                    if (current === 'bot-editor-scroll-tools' || current === 'bot-editor-scroll-routines') {
                        body.instructions = longBotInstructions;
                    }
                }
                else if (address.endsWith(`/bots/${botId}/notify`)) { body = { notifies: false }; }
                else if (address.endsWith(`/bots/${helperBotId}`)) { body = helperBot; }
                else if (address.endsWith(`/bots/${helperBotId}/definition`)) { body = { ...botDetail, id: helperBotId, name: 'Sample helper', handle: 'sample-helper' }; }
                else if (address.endsWith(`/bots/${helperBotId}/notify`)) { body = { notifies: false }; }
                else if (address.endsWith(`/bots/${helperBotId}/sandbox`)) { body = { available: false, hasSandbox: false, desktop: false, state: 'stopped' }; }
                else if (current === 'project-team' && address.endsWith(`/bots/${helperBotId}/threads`) && method === 'POST') {
                    body = { ...thread, botId: helperBotId, isMain: false, projectId };
                }
                else if (address.includes(`/bots/${helperBotId}/`)) { body = []; }
                else if (current === 'sandbox-paused' && address.endsWith('/sandbox/screen')) {
                    await route.fulfill({ contentType: 'image/png', body: Buffer.from(samplePng, 'base64') });
                    return;
                }
                else if ((current === 'sandbox-paused' || current === 'bot-editor-sandbox')
                    && (address.endsWith('/sandbox') || address.endsWith('/sandbox/resume'))) {
                    if (method === 'POST' && address.endsWith('/sandbox/resume')) {
                        sandboxState = 'running';
                    }
                    body = { available: true, hasSandbox: true, desktop: true, state: sandboxState, lastUsedAt: hoursFromNow(-1) };
                }
                else if (current === 'bot-editor-sandbox' && address.endsWith('/sandbox/options')) {
                    body = { available: true, openNetwork: true, maxIdleMinutes: 60, desktop: true };
                }
                else if (address.endsWith(`/bots/${botId}/sandbox`)) { body = { available: true, hasSandbox: true, desktop: current === 'conversation' || current === 'conversation-takeover', state: 'running' }; }
                else if (address === `/api/spaces/${spaceId}/git`) {
                    body = { hosts: [{ kind: 'github', displayName: 'Sample host', gitHost: 'git.example.test',
                        setupProblem: 'Sample host needs setup.', installAddress: null, acceptsPersonalAccess: true }], accounts: [] };
                }
                else if (address.endsWith(`/bots/${botId}/git`)) { body = []; }
                else if (address.endsWith('/sandbox/options')) { body = { available: true, maxIdleMinutes: 60 }; }
                else if (address.endsWith('/schedules/options')) { body = { allowCalls: true, maxCallBodyBytes: 1048576, maxCallsPerHour: 60 }; }
                else if (address.endsWith('/rules/options')) {
                    const sentenceRules = current === 'sentence-rule-no-model' ? 'no_decision_model'
                        : current === 'sentence-rule-off' ? 'turned_off'
                            : 'available';
                    // A later scene asks this again. The browser must not reuse the previous answer.
                    await route.fulfill({
                        json: { writtenPatterns: true, sentenceRules },
                        headers: { 'cache-control': 'no-store' },
                    });
                    return;
                }
                else if (address.endsWith('/limits/options')) {
                    body = current === 'bot-editor-limits'
                        ? { maxSteps: null, maxTokens: 2147483647, maxDelegations: 2147483647 }
                        : { maxSteps: 20, maxTokens: 10000, maxDelegations: 3 };
                }
                else if (current === 'memory-action-toast' && address.endsWith(`/bots/${botId}/memory`)) {
                    body = { enabled: true, nearlyFull: false, notes: memoryNotePresent ? [sampleNote] : [] };
                }
                else if (current === 'memory-action-toast' && address.endsWith(`/memory/notes/${sampleNote.id}`) && method === 'DELETE') {
                    memoryNotePresent = false;
                    body = { id: sampleNote.id, undo: 'sample undo receipt', undoUntil: new Date(Date.now() + 60000).toISOString() };
                }
                else if (current === 'memory-action-toast' && address.endsWith('/memory/notes/restore') && method === 'POST') {
                    memoryNotePresent = true;
                    body = sampleNote;
                }
                else if (address.endsWith(`/bots/${botId}/side-chats`)) {
                    if (current === 'side-chat-actions' && ++sideChatReads === 1) {
                        await sideChatReadGate;
                        await route.fulfill({ status: 503, json: { title: 'The sample side chats could not load.' } });
                        return;
                    }
                    if (current === 'side-chat-pages') {
                        const cursor = new URL(route.request().url()).searchParams.get('beforeId');
                        if (cursor === sideLinkThread.id) {
                            await olderSideChatReadGate;
                            body = { chats: [olderSideChat], older: null };
                        } else {
                            body = { chats: [sideLinkThread], older: { id: sideLinkThread.id, lastActivityAt: sideLinkThread.lastActivityAt } };
                        }
                    } else {
                        body = { chats: current === 'side-chat-actions' && !sideChatDeleted ? [sideLinkThread] : [], older: null };
                    }
                }
                else if (address.endsWith(`/threads/${sideLinkThread.id}`) && method === 'DELETE') {
                    sideChatDeleted = true;
                    await route.fulfill({ status: 204 });
                    return;
                }
                else if (address.endsWith(`/bots/${botId}/threads`)) {
                    body = current === 'conversation-links' ? [thread, sideLinkThread] : [thread];
                }
                else if (address.endsWith(`/threads/${sideLinkThread.id}`)) { body = sideLinkThread; }
                else if (address.endsWith(`/threads/${outreachDraftThreadId}`)) { body = outreachDraft; }
                else if (address.endsWith('/main-thread') || address.endsWith(`/threads/${thread.id}`)) {
                    body = current === 'project-team' ? { ...thread, botId: helperBotId, isMain: false, projectId }
                        : current === 'conversation-approval' ? { ...thread, activeRunId: approvalRunId } : thread;
                }
                else if (conversationThreadIds.some(id => address === `/api/spaces/${spaceId}/threads/${id}/models`)
                    && method === 'GET') {
                    if (current === 'conversation-status' && pickerMode === 'failed') {
                        await route.fulfill({ status: 500, json: { title: 'The sample models could not load.', status: 500 } });
                        return;
                    }

                    body = current === 'conversation-status'
                        ? conversationChoice()
                        : { botModel: bot.model, botModelName: bot.model, chosen: null, models: [{ model: bot.model, name: bot.model }] };
                }
                else if (current === 'conversation-status' && address.endsWith(`/threads/${thread.id}/model`) && method === 'PUT') {
                    const choice = route.request().postDataJSON();
                    modelChoiceRequests.push(choice);
                    chosenConversationModel = choice.model ?? null;
                    chosenConversationConnection = choice.connectionId ?? null;
                    chosenConversationEffort = choice.reasoningEffort ?? null;
                    chosenConversationWebSearch = choice.webSearch ?? null;
                    body = conversationChoice();
                }
                else if (address === `/api/spaces/${spaceId}/model-favorites` && method === 'PUT') {
                    modelFavoriteRequests.push(route.request().postDataJSON());
                    await route.fulfill({ status: 204 });
                    return;
                }
                else if (address === `/api/spaces/${spaceId}/models` && method === 'GET') {
                    body = pickerMode === 'empty' ? { models: [], unavailable: [] } : { models: conversationModels, unavailable: unavailableConnections };
                }
                else if (current === 'conversation-status' && address.endsWith(`/runs/${heldRun.id}/usage`)) {
                    body = { runId: heldRun.id, currency: 'USD', own: { inputTokens: 148180, outputTokens: 33921, cost: 0.03 } };
                }
                else if (current === 'conversation-picker-answered-elsewhere'
                    && address.endsWith(`/runs/${cardFixture[0].runId}/usage`)) {
                    body = { runId: cardFixture[0].runId, currency: 'USD', own: { inputTokens: 0, outputTokens: 0 } };
                }
                else if (address === `/api/spaces/${spaceId}/threads/search` && route.request().method() === 'POST') {
                    const { query } = route.request().postDataJSON() ?? {};
                    const hits = query === 'lighthouse'
                        ? [
                            {
                                messageId: searchTopMessageId,
                                threadId: thread.id,
                                botId,
                                botName: bot.name,
                                threadTitle: null,
                                inMainConversation: true,
                                fromBot: true,
                                sentAt: thread.lastActivityAt,
                                snippet: 'The lighthouse keeper visits on Tuesdays.',
                                matches: [{ start: 4, length: 10 }],
                            },
                            {
                                messageId: searchBottomMessageId,
                                threadId: thread.id,
                                botId,
                                botName: bot.name,
                                threadTitle: null,
                                inMainConversation: true,
                                fromBot: false,
                                sentAt: thread.lastActivityAt,
                                snippet: 'The lighthouse lamp was polished today.',
                                matches: [{ start: 4, length: 10 }],
                            },
                        ]
                        : [];
                    body = { hits, window: 2000, older: null };
                }
                else if (address.endsWith('/summary')) { body = { text: null }; }
                else if (address.endsWith('/seen')) { await route.fulfill({ status: 204 }); return; }
                else if (address.endsWith('/stream')) {
                    if (current === 'conversation-load-failed' || current === 'conversation-unusable-tool-request'
                        || sharedCardScenes.includes(current)
                        || current === 'conversation-status' || current === 'side-chat-actions'
                        || current === 'side-chat-pages') {
                        // A stream that ends triggers a reconnect and redraw. Keep these scenes on the same frame
                        // as they exercise retry, regenerated replies, and the composer and model popups.
                        return;
                    }

                    await route.fulfill({ contentType: 'text/event-stream', body: ': connected\n\n' });
                    return;
                }
                else if (address.endsWith(`/files/${sheetFileId}`) || address.endsWith(`/files/${lookPictureFileId}`)) {
                    if (address.endsWith(`/files/${sheetFileId}`)) { legacySheetReads++; }
                    const picture = address.endsWith(`/files/${sheetFileId}`) ? sampleSheetPng : Buffer.from(samplePng, 'base64');
                    await route.fulfill({ status: 200, contentType: 'image/png', body: picture });
                    return;
                }
                else if (address.endsWith(`/files/${cardPicture.id}/native-preview`)) {
                    body = { image: samplePng };
                }
                else if (address.endsWith(`/files/${cardText.id}`)) {
                    await route.fulfill({ contentType: 'text/plain', body: wholeCardText });
                    return;
                }
                else if (address.endsWith(`/files/${sampleFile.id}/native-preview`)) {
                    const attempt = ++previewRequests;
                    if (attempt === 1) {
                        await previewGate;
                    }

                    if (attempt === 5) {
                        await route.abort();
                        return;
                    }

                    if (attempt === 1) {
                        body = { markdown: `# Sample preview heading\n\n![Sample external image](${sampleImageAddress})` };
                    } else if (attempt === 2) {
                        body = {
                            pages: [
                                { number: 1, text: 'Sample PDF page one summary.' },
                                { number: 2, text: 'Sample PDF page two details.' },
                            ],
                        };
                    } else if (attempt === 3) {
                        body = {
                            diagram: {
                                direction: 'TD',
                                nodes: [
                                    { id: 'A', label: 'Upload file' },
                                    { id: 'B', label: 'Native preview' },
                                ],
                                edges: [{ from: 'A', to: 'B', label: 'bounded' }],
                            },
                        };
                    } else {
                        body = { refusal: attempt === 4 ? 1 : attempt === 6 ? 2 : 0 };
                    }
                }
                else if (address === `/api/spaces/${spaceId}/files/${sampleAudio.id}`) {
                    await route.fallback();
                    return;
                }
                else if (address.endsWith(`/files/${panelFile.id}/native-preview`)) {
                    body = { image: samplePng };
                }
                else if (address.endsWith(`/files/${oldPanelFile.id}/native-preview`)) {
                    body = { image: panelPreviewBroken ? 'iVBORw0KGgo=' : samplePng };
                }
                else if (address.endsWith(`/files/${retryPicture.id}/native-preview`)) {
                    retryPictureRequests++;
                    body = retryPictureRequests === 1 ? { refusal: 3 } : { image: samplePng };
                }
                else if (address.endsWith(`/files/${exhaustedPicture.id}/native-preview`)) {
                    exhaustedPictureRequests++;
                    body = { refusal: 3 };
                }
                else if (concurrentPictures.some(file => address.endsWith(`/files/${file.id}/native-preview`))) {
                    concurrentPictureRequests++;
                    // Hold the first batch to check the limit. Remounts of the conversation can load it again.
                    if (concurrentPictureRequests <= concurrentPictures.length) {
                        activeConcurrentPictureRequests++;
                        maxConcurrentPictureRequests = Math.max(
                            maxConcurrentPictureRequests,
                            activeConcurrentPictureRequests);
                        await new Promise(resolve => heldConcurrentPictures.push(resolve));
                        activeConcurrentPictureRequests--;
                    }
                    body = { image: samplePng };
                }
                else if (conversationThreadIds.some(id => address.endsWith(`/threads/${id}/attachment-rules`))) {
                    body = { maxFileBytes: 26214400, maxFilesPerMessage: 10, modelReadsImages: true, hasSandbox: true };
                }
                else if (address.endsWith(`/threads/${thread.id}/files`) && route.request().method() === 'POST') {
                    const uploaded = new URL(route.request().url()).searchParams.get('name') ?? '';
                    const bytes = route.request().postDataBuffer() ?? Buffer.alloc(0);
                    uploadedFiles.push({ name: uploaded, bytes });
                    const number = String(uploadedFiles.length).padStart(3, '0');
                    await route.fulfill({
                        status: 201,
                        json: {
                            id: `0196f1a0-0000-7000-8000-000000000${number}`, name: uploaded,
                            contentType: 'image/png', kind: 'image', size: bytes.length, width: 16, height: 16,
                        },
                    });
                    return;
                }
                else if (/\/files\/[^/]+$/.test(address) && route.request().method() === 'DELETE') {
                    await route.fulfill({ status: 204 });
                    return;
                }
                else if (address.endsWith(`/threads/${thread.id}/messages`) && route.request().method() === 'POST') {
                    const sent = JSON.parse(route.request().postData() ?? '{}');
                    if (current === 'conversation-preferences' && sent.text === 'Sample follow-up') {
                        await route.fulfill({ json: { message: queuedFollowUp, run: heldRun } });
                        return;
                    }
                    if (current === 'conversation-reply') {
                        const source = replyMessages.find(message => message.id === sent.quote?.messageId);
                        assert(source && sent.quote.threadId === thread.id, 'A reply names its source in this conversation.');
                        const author = source.role === 'user' ? person.displayName : bot.name;
                        const message = {
                            id: `0196f1a0-0000-7000-8000-${String(810 + replyMessages.length).padStart(12, '0')}`,
                            threadId: thread.id, position: replyMessages.length + 1, role: 'user', authorUserId: person.userId,
                            parts: [{ kind: 'quote', quotedMessageId: source.id, author,
                                quotedAuthorUserId: source.authorUserId ?? null, text: source.parts[0].text },
                            { kind: 'text', text: sent.text }], createdAt: thread.lastActivityAt,
                        };
                        replyMessages.push(message);
                        await route.fulfill({ json: { message, run: heldRun } });
                        return;
                    }

                    if (sent.answer && ['conversation-picker-answered-elsewhere', 'conversation-form-answered-elsewhere'].includes(current)) {
                        cardAnsweredElsewhere = true;
                        await route.fulfill({
                            status: 409,
                            json: { title: 'This card has already been answered, or the conversation has moved on.', status: 409 },
                        });
                        return;
                    }

                    if (current === 'conversation-form' && formRefusal && sent.answer) {
                        await formRefusal;
                        formRefusal = null;
                        await route.fulfill({
                            status: 500,
                            json: { title: 'The connection was interrupted.', status: 500 },
                        });
                        return;
                    }
                    const parts = sent.answer ? [
                        { kind: 'text', text: current === 'conversation-picker' ? lastPickerChoice
                            : current === 'conversation-form' ? 'Submitted the sample form' : 'Continue' },
                        { kind: 'answer', answer: sent.answer },
                    ] : [{ kind: 'text', text: sent.text ?? '' }];
                    body = {
                        message: {
                            id: '0196f1a0-0000-7000-8000-00000000000a', threadId: thread.id, position: 2, role: 'user',
                            parts, createdAt: '2026-11-18T00:00:01Z',
                        },
                        run: heldRun,
                    };
                }
                else if (address.endsWith(`/messages/${queuedFollowUp.id}/steer`) && method === 'POST') {
                    assert.equal(new URL(route.request().url()).searchParams.get('runId'), heldRun.id);
                    body = { ...queuedFollowUp, steers: true };
                }
                else if (address.endsWith(`/runs/${heldRun.id}`)) { body = heldRun; }
                else if (address.endsWith(`/runs/${heldRun.id}/events`)) {
                    // The run has started and is not finished: one event, and the stream then closes without an end for it.
                    const started = {
                        seq: 1, runId: heldRun.id, type: 'run.started', createdAt: heldRun.startedAt,
                        data: JSON.stringify({ status: 'running', reason: null, error: null, attempt: 1, usage: null }),
                    };
                    await route.fulfill({ contentType: 'text/event-stream', body: `id: 1\ndata: ${JSON.stringify(started)}\n\n` });
                    return;
                }
                else if (address.endsWith(`/runs/${approvalRunId}`)) { body = approvalRun; }
                else if (address.endsWith(`/runs/${approvalRunId}/events`)) {
                    await route.continue();
                    return;
                }
                else if (address.endsWith(`/runs/${outreachRunId}`)) {
                    body = { ...approvalRun, id: outreachRunId, rootRunId: outreachRunId,
                        threadId: outreachDraftThreadId, lastEventSeq: outreachApprovalEvents.length + outreachAnswerEvents.length };
                }
                else if (address.endsWith(`/runs/${outreachRunId}/events`)) {
                    await route.continue();
                    return;
                }
                else if (/^\/api\/spaces\/[^/]+\/tool-calls\/[^/]+\/decision$/.test(address) && route.request().method() === 'POST') {
                    approvalDecisions.push({
                        toolCallId: address.split('/')[5],
                        approved: route.request().postDataJSON()?.approved,
                    });
                    const decision = approvalDecisions.at(-1);
                    if (decision.toolCallId === outreachCallId) {
                        const draft = outreachMessages.at(-1);
                        const stored = outreachStored.get(draft.id) ?? draft.outreach;
                        const state = decision.approved ? 'approved' : 'denied';
                        outreachStored.set(draft.id, { ...stored, approval: { ...stored.approval, state } });
                        outreachAnswerEvents = [{
                            ...approvalEvent(5, `tool.${state}`, { toolCallId: outreachCallId, decidedByUserId: person.userId }),
                            runId: outreachRunId,
                        }];
                        if (decision.approved) {
                            outreachAnswerEvents.push({
                                ...approvalEvent(6, 'tool.started', { toolCallId: outreachCallId }), runId: outreachRunId,
                            });
                        }
                        await route.fulfill({ json: { ...approvalRun, id: outreachRunId, threadId: outreachDraftThreadId } });
                        for (const stream of outreachStreams) {
                            sendApprovalEvents(stream, outreachAnswerEvents);
                        }
                        return;
                    }
                    await route.fulfill({ json: approvalRun });
                    const seq = approvalInitialEvents.length + approvalAnswerEvents.length;
                    const answered = [
                        approvalEvent(seq + 1, decision.approved ? 'tool.approved' : 'tool.denied',
                            { toolCallId: decision.toolCallId, decidedByUserId: person.userId }),
                        ...(decision.approved ? [approvalEvent(seq + 2, 'tool.started', { toolCallId: decision.toolCallId })] : []),
                    ];
                    approvalAnswerEvents.push(...answered);
                    for (const stream of approvalStreams) {
                        sendApprovalEvents(stream, answered);
                    }
                    return;
                }
                else if (address.endsWith(`/threads/${thread.id}/messages/${unusableReplyId}/regenerate`) && route.request().method() === 'POST') {
                    unusableRegenerateRequests++;
                    await route.fulfill({
                        status: 202,
                        json: { message: unusableMessages[2], run: heldRun },
                    });
                    return;
                }
                else if (current === 'conversation-outreach' && /\/messages\/[0-9a-f-]+\/outreach\/(?:feedback|dismiss)$/.test(address)) {
                    const sent = JSON.parse(route.request().postData() ?? '{}');
                    outreachAnswers.push({ address, sent });
                    const answered = outreachMessages.find(message => address.includes(`/messages/${message.id}/`));
                    const stored = {
                        ...answered.outreach,
                        ...(outreachStored.get(answered.id) ?? {}),
                        ...(address.endsWith('/dismiss') ? { state: 'dismissed' } : { feedback: sent.feedback ?? null }),
                    };
                    outreachStored.set(answered.id, stored);
                    body = stored;
                }
                else if (current === 'conversation-reactions' && /\/messages\/[0-9a-f-]+\/reactions(?:\/[a-z]+)?$/.test(address)) {
                    const match = address.match(/\/messages\/([0-9a-f-]+)\/reactions(?:\/([a-z]+))?$/);
                    const messageId = match[1];
                    const key = match[2];
                    if (method === 'GET') {
                        body = reactionState.get(messageId) ?? [];
                    } else if (method === 'PUT') {
                        if (key === 'question' && !reactionFailed) {
                            reactionFailed = true;
                            await route.fulfill({ status: 500, json: { title: 'Sample: the server is unavailable.', status: 500 } });
                            return;
                        }

                        reactionState.set(messageId, withReaction(reactionState.get(messageId) ?? [], key));
                        body = reactionState.get(messageId);
                    } else {
                        reactionState.set(messageId, withoutReaction(reactionState.get(messageId) ?? [], key));
                        body = reactionState.get(messageId);
                    }
                }
                else if (address.endsWith('/messages') && route.request().method() === 'GET') {
                    if (current === 'conversation-load-failed' && ++conversationLoadRequests === 1) {
                        await route.fulfill({ status: 500, json: { title: 'Sample: the server is unavailable.', status: 500 } });
                        return;
                    }

                    const sideChat = address.endsWith(`/threads/${sideLinkThread.id}/messages`);
                    body = current === 'conversation-takeover' ? [takeoverMessage]
                        : current === 'conversation-file-card' ? [fileCardMessage]
                        : current === 'conversation-delegation' ? [delegationMessage]
                        : current === 'conversation-reply' ? replyMessages
                        : current === 'conversation-card-answer-quote' ? quoteFixture
                        : current === 'conversation-picker' ? cardConversation(pickerCall)
                        : current === 'conversation-form-long' ? cardConversation(formCall, JSON.stringify(longForm))
                        : current === 'conversation-form-closed' ? [...cardConversation(formCall), {
                            ...formResponse, parts: [{ kind: 'text', text: 'Use the usual meeting room.' }],
                        }]
                        : current === 'conversation-form-read-only' || current === 'conversation-form-answered-by-someone-else'
                            ? [
                                ...cardConversation(formCall).map(message => ({ ...message, runPrincipalUserId: botId })),
                                ...(current === 'conversation-form-answered-by-someone-else' ? [formResponse] : []),
                            ]
                        : formScenes.includes(current)
                            ? [...cardConversation(formCall), ...(cardAnsweredElsewhere ? [formResponse] : [])]
                        : Object.hasOwn(displayCalls, current)
                            ? cardConversation(displayCalls[current], current === 'conversation-unknown-card' ? unknownCard : null)
                        : current === 'conversation-picker-answered-elsewhere'
                            ? cardAnsweredElsewhere ? [...cardConversation(pickerCall), {
                                ...cardFixture[2],
                                threadId: thread.id,
                                parts: [
                                    { kind: 'text', text: pickerCard.choices[1] },
                                    { kind: 'answer', answer: { toolCallId: pickerCall, choices: [1] } },
                                ],
                            }] : cardConversation(pickerCall)
                        : current === 'conversation-quick-replies' ? cardConversation(quickReplyCall)
                        : current === 'conversation-status'
                        ? [{ ...messages[0], parts: [messages[0].parts[0]], runId: heldRun.id,
                            runPrincipalUserId: person.userId, model: bot.model }]
                        : current === 'conversation-links'
                        ? [{
                            ...messages[0],
                            id: sideChat ? '0196f1a0-0000-7000-8000-000000000099' : messages[0].id,
                            threadId: sideChat ? sideLinkThread.id : thread.id,
                            parts: [
                                { kind: 'text', text: 'Sample reply with a source.' },
                                {
                                    kind: 'source',
                                    text: sideChat ? 'Sample side source' : 'Sample external source',
                                    url: `${origin}/sample-external`,
                                },
                                { kind: 'source', text: 'Sample unsafe source', url: 'javascript:alert(1)' },
                            ],
                        }]
                        : current === 'conversation-unusable-tool-request'
                            ? (unusableRegenerateRequests > 0 ? unusableMessages.slice(0, 3) : unusableMessages)
                            : current === 'conversation-search' ? searchMessages
                                : ['conversation-jump', 'conversation-preferences'].includes(current) ? approvalMessages.slice(0, 16)
                                : current === 'conversation-approval' ? (sharedCardsOnly ? approvalMessages.slice(-2) : approvalMessages)
                                : address.endsWith(`/threads/${outreachDraftThreadId}/messages`) ? [outreachApprovalMessage]
                                    : current === 'conversation-outreach'
                                        ? outreachMessages.map(message => ({ ...message, outreach: outreachStored.get(message.id) ?? message.outreach }))
                                : current === 'conversation-reactions'
                                    ? reactionMessages.map(message => ({ ...message, reactions: reactionState.get(message.id) ?? [] }))
                                    : messages;
                }
                else if (address.endsWith('/messages')) { body = current === 'conversation-search' ? searchMessages : messages; }
                else if (address.endsWith(`/bots/${botId}/files`)) { body = exchangedFiles; }
                else if (address.endsWith(`/files/${htmlFileId}/preview`) && route.request().method() === 'POST') {
                    body = { address: `${previewOrigin}/preview/file?grant=sample-grant`, problem: null, grant: 'sample-grant' };
                }
                else if (address.endsWith(`/files/${htmlFileId}/preview/revoke`) && route.request().method() === 'POST') {
                    revokedPreviewGrants.push(JSON.parse(route.request().postData() ?? '{}').grant);
                    await route.fulfill({ status: 204 });
                    return;
                }
                else if (address.endsWith('/files/rules')) { body = { maxFileBytes: 26214400 }; }
                else if (address.endsWith('/tool-events')) { body = current === 'conversation-unusable-tool-request' ? handoffToolEvents
                    : current === 'conversation-delegation' ? delegationEvents : []; }
                // The zones the server knows, as the routine form offers them; the browser's own zone is one of them.
                else if (address === '/api/time-zones') {
                    if (current === 'routine-zones-failed') {
                        await route.fulfill({ status: 500, json: { title: 'Sample failure.' } });
                        return;
                    }
                    body = timeZoneSample;
                }
                // A page of the space's routines for an owner, the person's own for a member.
                else if ((address === `/api/spaces/${spaceId}/schedules/page` || address === `/api/spaces/${spaceId}/schedules/mine`)
                    && method === 'GET' && current?.startsWith('routines')) {
                    if (current === 'routines-failed') {
                        await route.fulfill({ status: 500, json: { title: 'Sample failure.' } });
                        return;
                    }
                    const after = new URL(route.request().url()).searchParams.get('after');
                    if (address.endsWith('/mine')) {
                        body = routinesSample;
                    } else if (current === 'routines-empty') {
                        body = { schedules: [], next: null };
                    } else if (after === routinesSample.at(-1).id) {
                        await routinesPageReady;
                        body = {
                            schedules: [sampleRoutine(5, '0 7 * * *', 'Sample weekly briefing, switched off.', false, null)],
                            next: null,
                        };
                    } else {
                        body = { schedules: routinesSample, next: routinesSample.at(-1).id };
                    }
                }
                else if (address === `/api/spaces/${spaceId}/schedules/page` && method === 'GET') {
                    // A routines read can reach the fixture after the next scene has begun.
                    body = { schedules: [], next: null };
                }
                else if (address.endsWith('/schedules/check') && current === 'routine-zones-failed') {
                    await route.fulfill({ status: 500, json: { title: 'Sample failure.' } });
                    return;
                }
                else if (address.endsWith('/schedules/check')) { body = { problem: null, next: [] }; }
                else if (address.endsWith('/schedules/0196f1a0-0000-7000-8000-000000000007') && method === 'PUT') {
                    const sent = route.request().postDataJSON();
                    body = { ...sent, id: '0196f1a0-0000-7000-8000-000000000007', botId, ownerUserId: person.userId };
                }
                else if (address.endsWith('/schedules') && current === 'quiet-routine' && method === 'POST') {
                    const sent = route.request().postDataJSON();
                    body = { ...sent, id: '0196f1a0-0000-7000-8000-000000000008', botId, ownerUserId: person.userId };
                }
                else if (address.endsWith('/schedules') && (current === 'quiet-routine' || current === 'bot-editor-scroll-routines')) {
                    body = [{
                        id: '0196f1a0-0000-7000-8000-000000000007', botId, ownerUserId: person.userId,
                        cron: '0 9 * * *', timeZone: 'UTC', prompt: 'Sample check for overdue invoices.',
                        threadMode: 'new_thread', enabled: true, nextRunAt: '2026-11-29T09:00:00Z',
                        lastRunAt: '2026-11-28T09:00:00Z', lastOutcome: 'silent',
                    }];
                }
                else if (address.endsWith('/rules/read-sentence') && method === 'POST') {
                    const sent = route.request().postDataJSON() ?? {};
                    const sentence = typeof sent.sentence === 'string' ? sent.sentence : '';
                    const reply = current === 'sentence-rule-reply';
                    body = {
                        draft: {
                            name: sentence.slice(0, 100),
                            enabled: true,
                            checkpoint: reply ? 'before_reply' : 'before_tool',
                            effect: reply ? 'block' : 'ask',
                            conditions: reply
                                ? [{ kind: 'judged', statement: sentence }]
                                : [
                                    { kind: 'tool_kind', toolKinds: ['write', 'critical'] },
                                    { kind: 'judged', statement: sentence },
                                ],
                        },
                        note: current === 'sentence-rule-unread' ? 'The reading could not be made.' : null,
                    };
                }
                else if (address.endsWith('/rules') && method === 'POST' && current === 'sentence-rule-reply') {
                    // The same shape as a rule the list returns. Copying the request back can add properties the
                    // page cannot read, and then the saved rule, including the whole-reply note, never appears.
                    // 201 is what creating a rule answers with.
                    await route.fulfill({
                        status: 201,
                        json: {
                            id: '0196f1a0-0000-7000-8000-0000000000a8',
                            botId,
                            botName: 'Sample bot',
                            inherited: false,
                            name: 'Always ask me before sending an email.',
                            enabled: true,
                            position: 0,
                            checkpoint: 'before_reply',
                            effect: 'block',
                            conditions: [{ kind: 'judged', statement: 'Always ask me before sending an email.' }],
                            notes: [],
                        },
                    });
                    rulesSeen.push('fulfilled create');
                    return;
                }
                else if (address.endsWith('/rules/try') && method === 'POST') {
                    const outcome = current === 'sentence-rule-passes'
                        ? { effect: null, judgment: 'passes', probability: 0.05 }
                        : current === 'sentence-rule-unsure'
                            ? { effect: 'ask', judgment: 'unsure', probability: 0.61 }
                            : { effect: 'ask', judgment: 'applies', probability: 0.92 };
                    body = {
                        effect: outcome.effect,
                        ruleId: '0196f1a0-0000-7000-8000-0000000000a7',
                        ruleName: 'Always ask me before sending an email.',
                        why: 'the sentence',
                        redactedText: null,
                        redactedJson: null,
                        applied: ['Always ask me before sending an email.'],
                        catchesCommonForms: false,
                        judgment: outcome.judgment,
                        probability: outcome.probability,
                    };
                }
                else if (address.endsWith('/rules') && method === 'GET' && ['sentence-rule-saved', 'sentence-rule-applies', 'sentence-rule-passes', 'sentence-rule-unsure'].includes(current)) {
                    body = [{
                        id: '0196f1a0-0000-7000-8000-0000000000a7',
                        botId,
                        botName: 'Sample bot',
                        inherited: false,
                        name: 'Always ask me before sending an email.',
                        enabled: true,
                        position: 0,
                        checkpoint: 'before_tool',
                        effect: 'ask',
                        conditions: [
                            { kind: 'tool_kind', toolKinds: ['write', 'critical'] },
                            { kind: 'judged', statement: 'Always ask me before sending an email.' },
                        ],
                        notes: [],
                    }];
                }
                // The rules for all bots: one locked, one switched off for one bot.
                else if (address === `/api/spaces/${spaceId}/rules` && method === 'GET' && current === 'rules') { body = spaceRules; }
                else if (address.endsWith(`/bots/${botId}/tools`)
                    && (current === 'bot-editor-tools' || current === 'bot-editor-approvals' || current === 'bot-editor-scroll-tools')) { body = editorTools; }
                else if (address.endsWith(`/bots/${botId}/tools`)
                    || ['/rules', '/schedules'].some(suffix => address.endsWith(suffix))) { body = []; }
                else if (address.endsWith('/status')) { body = { serverRowsShown: true, rows: [{ area: 'server', name: 'Sample database', state: 'ok', summary: 'Sample: working.', checkedAt: null }, { area: 'space', name: 'Sample model', state: 'problem', summary: 'Sample: not answering.', checkedAt: null }] }; }
                // A run's own usage, for a reply that names its run.
                else if (/\/runs\/[0-9a-f-]+\/usage$/.test(address)) {
                    body = { runId: address.split('/').at(-2), currency: 'usd', own: { inputTokens: 0, outputTokens: 0 }, tree: null };
                }
                else if (address.endsWith('/usage')) {
                    body = { period: current === 'usage' ? '30d' : '7d', since: thread.lastActivityAt, currency: 'usd', crew: current === 'usage' ? [usage] : [] };
                }
                else if (address.endsWith(`/usage/bots/${botId}/runs`)) { body = { botId, currency: 'usd', runs: [] }; }
                else if (address.endsWith('/tool-connections')) { body = current === 'tools-empty' || current === 'tools-add' ? [] : [{ id: connectionId, name: 'Sample tools', slug: 'sample-tools', url: 'https://tools.example.test/mcp', authKind: 'header', trust: 'untrusted', protocolMode: 'automatic', status: 'ready', negotiatedProtocol: null, lastListedAt: null, lastError: null, signInScope: 'space', signIn: null }]; }
                else if (address.endsWith(`/tool-connections/${connectionId}/tools`)) { body = current === 'tools-review' ? [{ id: botId, connectionId, name: 'sample', modelName: 'sample__sample', title: 'Sample tool', description: 'Sample changed description', sensitivity: 'read', state: 'available', lastSeenAt: '2026-11-18T00:00:00Z', needsReview: true, definitionHash: 'sample-current', reviewed: { title: 'Sample tool', description: 'Sample original description', inputSchema: '{}' } }] : []; }
                // The phone app on the tool connections page reads this beside the tool servers, and its own screen
                // reads it again. The tools a ready provider adds are the plain words the server would offer bots.
                else if (address.endsWith('/phone-connections')) {
                    const bland = {
                        kind: 'bland', displayName: 'Bland', keyHint: 'Made in your Bland account, under API keys.',
                        capabilities: ['calls'],
                        tools: ['Place a phone call', 'Check a phone call', 'Read a call transcript'],
                    };
                    body = {
                        connections: current === 'phone-connected'
                            ? [{ ...bland, hasKey: true, status: 'ready', testedAt: '2026-11-28T14:05:00Z', lastError: null }]
                            : [],
                        kinds: [bland],
                        phoneCallsAllowed: current !== 'phone-off',
                    };
                }
                else if (address === `/api/spaces/${spaceId}/threads` && method === 'GET') {
                    body = projectMoved ? [{ ...projectOutsideThread, projectId }] : [projectOutsideThread];
                }
                else if (address === `/api/spaces/${spaceId}/threads/${projectOutsideThreadId}/project` && method === 'PUT') {
                    const sent = JSON.parse(route.request().postData() ?? '{}');
                    projectMoved = sent.projectId != null;
                    body = projectMoved ? { ...projectOutsideThread, projectId } : projectOutsideThread;
                }
                else if (address === `/api/spaces/${spaceId}/projects` && method === 'GET') {
                    if (current === 'projects-failed') {
                        await route.fulfill({ status: 503, json: { title: 'Sample: the server is unavailable.', status: 503 } });
                        return;
                    }
                    body = current === 'projects-empty' ? [] : [projectSummary];
                }
                else if (address === `/api/spaces/${spaceId}/projects/${projectId}` && method === 'GET') {
                    if (current === 'project-loading') { heldRoute = route; return; }
                    if (current === 'project-failed') {
                        await route.fulfill({ status: 503, json: { title: 'Sample: the server is unavailable.', status: 503 } });
                        return;
                    }
                    if (current === 'project-missing') {
                        await route.fulfill({ status: 404, json: { title: 'Project not found.', status: 404 } });
                        return;
                    }
                    body = current === 'project-team' ? { ...projectSummary, botIds: [botId, helperBotId] } : projectSummary;
                }
                else if (address === `/api/spaces/${spaceId}/projects/${projectId}/threads` && method === 'GET') {
                    body = projectMoved ? [{ ...projectOutsideThread, projectId }] : [];
                }
                else if (address === `/api/spaces/${spaceId}/projects/${projectId}/files` && method === 'GET') {
                    body = [projectFile];
                }
                else if (address.endsWith('/extensions')) { body = current === 'extensions' ? [sampleExtension] : []; }
                // The themes a space's extensions offer, read when a person signs in and when the appearance choices open.
                else if (address.endsWith('/themes')) { body = []; }
                else { await route.fulfill({ status: 404, body: '' }); return; }
                await route.fulfill({ json: pagedMessages ? { messages: body, hasEarlier: false } : body });
            });
            if (!formsOnly && !sharedCardsOnly && !onlyScenes) {
                current = 'bot-editor-scroll-tools';
                const visibleTools = page.getByRole('group', { name: 'Every tool in Built in for Sample bot', exact: true });
                await checkBotSectionKeepsPosition(page, 'Tools', 'Tools, 1 allowed · 1 ask first', visibleTools);
                await page.screenshot({ path: path.join(pictures, `bot-editor-tools-first-open-${width}-${theme}.png`) });
                current = 'bot-editor-scroll-routines';
                const routineResult = page.getByText('and finished quietly', { exact: false });
                await checkBotSectionKeepsPosition(page, 'Routines', 'Routines, 1 routine', routineResult);
                await page.screenshot({ path: path.join(pictures, `bot-editor-routines-first-open-${width}-${theme}.png`) });
                progress(`bot editor disclosure position ${width} ${theme}`);
                current = 'quiet-routine';
                await checkQuietRoutine(page, width, theme);
                await checkDailyReview(page, width, theme);
                await checkRoutineFallback(page, width, theme, name => { current = name; });
                progress(`quiet routine ${width} ${theme}`);
            }
            const allScreens = [...screens, ...nativeProjectScreens];
            const activeScreens = onlyScenes ? allScreens.filter(([name]) => onlyScenes.includes(name))
                : sharedCardsOnly ? screens.filter(([name]) => sharedCardScenes.includes(name))
                : formsOnly ? screens.filter(([name]) => formScenes.includes(name)) : allScreens;
            for (const [name, address, title, heading = title] of activeScreens) {
                current = name;
                cardAnsweredElsewhere = false;
                savedModel = {};
                const rulesBefore = rulesSeen.length;
                const titleBefore = await page.title();
                if (name.startsWith('model-sign-in-')) {
                    modelSignInCancels = 0;
                    modelSignInFinishes = 0;
                }
                if (name === 'project' || name === 'project-member') { projectMoved = false; }
                if (name === 'conversation-load-failed') { conversationLoadRequests = 0; }
                if (name === 'conversation-outreach') {
                    outreachAnswers = [];
                    outreachStored = new Map();
                    outreachAnswerEvents = [];
                }
                if (name === 'conversation-reactions') {
                    reactionState = new Map();
                    reactionFailed = false;
                }
                if (name === 'conversation-reply') { replyMessages = structuredClone([...replySources, botReplyWithQuote]); }
                if (name === 'conversation-approval') {
                    approvalDecisions = [];
                    approvalAnswerEvents = [];

                }
                const editorLoaded = name === 'bot-editor' || name === 'bot-editor-limits' || name === 'bot-editor-sandbox'
                    ? page.waitForResponse(response => response.ok()
                        && response.request().method() === 'GET'
                        && new URL(response.url()).pathname === `/api/spaces/${spaceId}/bots/${botId}/sandbox`)
                    : null;
                const savedPicture = name === 'bots-saved-picture' || name === 'bot-look-saved-picture'
                    ? page.waitForResponse(response => new URL(response.url()).pathname === `/api/spaces/${spaceId}/files/${lookPictureFileId}`)
                    : null;
                const target = address;
                if (Object.hasOwn(headerNames, name)) {
                    await page.emulateMedia({ reducedMotion: 'no-preference' });
                }
                if (name === 'models' || name === 'model-catalog' || name === 'appearance' || name === 'git-setup' || name === 'not-found' || name === 'account' || name === 'sign-in' || name === 'project-member' || name === 'project-team' || name === 'rule-checks-member'
                    || name === 'instructions' || name === 'instructions-member' || name === 'rules' || name === 'rules-member'
                    || name === 'approvals' || name === 'approvals-member' || name.startsWith('routines')
                    || name === 'computers' || name.startsWith('computers-')
                    || name === 'bot-defaults-member' || name === 'bot-defaults'
                    || name === 'bot-editor-defaults' || name === 'bot-new-defaults'
                    || name === 'bots-deep' || name === 'bots-saved-picture' || name === 'sandbox-paused' || name === 'bot-editor-sandbox'
                    || name === 'rule-checks-off' || name === 'sentence-rule-no-model' || name === 'sentence-rule-off'
                    || name === 'sentence-rule-reply' || name.startsWith('bot-look-') || name === 'bot-editor-limits'
                    || name.startsWith('model-sign-in-') || name === 'bot-editor-model-picker'
                    || (onlyScenes && name === 'conversation') || name === 'conversation-load-failed' || name === 'conversation-jump' || name === 'conversation-preferences' || name === 'conversation-panels'
                    || Object.hasOwn(headerNames, name)
                    || name === 'conversation-picker' || name === 'conversation-quick-replies'
                    || name === 'conversation-reactions' || name === 'conversation-outreach' || name === 'conversation-card-answer-quote' || name === 'conversation-reply'
                    || name === 'conversation-picker-answered-elsewhere' || sharedCardScenes.includes(name) || formScenes.includes(name)
                    || page.url() === 'about:blank' || Object.hasOwn(displayCalls, name)) {
                    // A fresh runtime, so the conversation reads from the start and meets the failed answer.
                    await page.goto(`${origin}${target}`);
                    await page.locator('.uno-loader').waitFor({ state: 'hidden', timeout: 60000 });
                } else {
                    // Exercise the browser-history integration while keeping the already-started runtime.
                    await page.evaluate(target => { history.pushState(null, '', target); dispatchEvent(new PopStateEvent('popstate')); }, target);
                }
                await page.waitForFunction(title => document.title === title || (document.title.startsWith(title) && /^[\s·\-\u2014|]/.test(document.title.slice(title.length))), title, { timeout: 15000 }).catch(async error => {
                    throw new Error(`${name} at ${width}px in ${theme} expected title "${title}" but found "${await page.title()}" at ${page.url()}.\n${errors.join('\n')}`, { cause: error });
                });
                await page.waitForTimeout(600);
                const pageHeading = page.getByRole('heading', { name: heading, exact: true });
                // The Look route scrolls directly to the picture. Its editor heading can be outside
                // the browser's accessibility tree by the time the fixture is ready.
                const screenReady = name === 'bot-look-saved-picture'
                    ? page.getByRole('button', { name: 'Remove picture', exact: true })
                    : (name === 'conversation' ? pageHeading.first() : pageHeading);
                await screenReady.waitFor({ state: 'attached', timeout: 10000 });
                if (name === 'bot-editor') {
                    await editorLoaded;
                    await page.getByRole('textbox', { name: 'Instructions', exact: true }).waitFor({ state: 'attached' });
                }
                if (name === 'bot-editor-limits') {
                    await editorLoaded;
                    await page.getByLabel('Accept requests from other bots', { exact: true }).waitFor({ state: 'visible' });
                }
                if (name === 'bot-editor-sandbox') {
                    await editorLoaded;
                    await page.getByRole('button', { name: /^Sandbox,/ }).dispatchEvent('click');
                    const open = page.getByRole('link', { name: 'Open the sandbox', exact: true });
                    const bounds = await showOnCanvas(page, open);
                    await page.mouse.move(width / 2, 500);
                    await page.mouse.wheel(0, Math.max(0, bounds.y - 160));
                    await page.waitForTimeout(400);
                    const desktop = await showOnCanvas(page, page.getByLabel('Desktop', { exact: true }));
                    assert(desktop.x >= 0 && desktop.x + desktop.width <= width, 'The desktop control stays in the editor.');
                }
                if (name === 'bot-editor-tools') {
                    await page.getByRole('button', { name: 'Tools, 1 allowed · 1 ask first', exact: true }).dispatchEvent('click');
                    await page.getByRole('group', { name: 'Every tool in Built in for Sample bot', exact: true }).waitFor({ state: 'attached' });
                    const permissionSearch = page.getByRole('textbox', { name: 'Search permissions', exact: true });
                    await permissionSearch.fill('file writer');
                    await page.getByText('Sample file writer', { exact: true }).waitFor({ state: 'attached' });
                    await page.getByText('Sample current time', { exact: true }).waitFor({ state: 'detached' });
                    await permissionSearch.fill('not a permission');
                    await page.getByText('No permissions match “not a permission”. Try another name or description.', { exact: true })
                        .waitFor({ state: 'attached' });
                    await permissionSearch.press('ControlOrMeta+a');
                    await permissionSearch.press('Backspace');
                    await page.getByText('Sample current time', { exact: true }).waitFor({ state: 'attached' });
                    await page.getByRole('button', { name: 'Sample tools, 1 of 2 on', exact: true }).dispatchEvent('click');
                    const serverTools = page.getByRole('group', { name: 'Every tool in Sample tools for Sample bot', exact: true });
                    await serverTools.waitFor({ state: 'attached' });
                    await page.getByText('No tools in this group are marked read-only.', { exact: true }).waitFor({ state: 'attached' });
                    await serverTools.locator('input[aria-label="Read only"][aria-disabled="true"]')
                        .waitFor({ state: 'attached', timeout: 5000 });
                    assert(await serverTools.getByRole('radio', { name: 'Ask', exact: true }).isEnabled());
                    assert(await serverTools.getByRole('radio', { name: 'Allow', exact: true }).isEnabled());
                    await serverTools.scrollIntoViewIfNeeded();
                }
                if (name === 'bot-editor-approvals') {
                    await page.getByRole('button', { name: 'Tools, 1 allowed · 1 ask first', exact: true }).dispatchEvent('click');
                    const level = page.getByRole('combobox', { name: 'Approvals', exact: true });
                    await level.waitFor({ state: 'attached', timeout: 10000 });
                    await page.getByRole('link', { name: 'Change approvals for all bots', exact: true }).waitFor({ state: 'attached' });
                    await page.getByRole('group', { name: 'Every tool in Built in for Sample bot', exact: true }).scrollIntoViewIfNeeded();
                    await level.focus();
                    await page.mouse.move(width / 2, 500);
                    await page.mouse.wheel(0, 360);
                    await page.waitForTimeout(400);
                }
                if (savedPicture) {
                    assert((await savedPicture).ok(), `${name} loads the saved still picture`);
                    assert.equal(legacySheetReads, 0, `${name} never requests a saved animation sheet`);
                }
                if (name === 'bot-look-saved-picture') {
                    assert.equal(await page.getByRole('radio', { name: 'Animated', exact: true }).count(), 0);
                    await page.getByRole('button', { name: /^Live avatar/ }).dispatchEvent('click');
                    await page.getByRole('link', { name: 'Browse default Simli faces', exact: true }).waitFor({ state: 'attached' });
                    await page.getByRole('link', { name: 'Create an avatar in Simli', exact: true }).waitFor({ state: 'attached' });
                    await page.getByRole('button', { name: 'Load Simli faces', exact: true }).dispatchEvent('click');
                    const faces = page.getByRole('combobox', { name: 'Faces in your Simli account', exact: true });
                    await faces.press('Enter');
                    await page.getByRole('option', { name: 'Sample face', exact: true }).waitFor({ state: 'attached' });
                    await page.keyboard.press('Escape');
                    const faceId = page.getByRole('textbox', { name: 'Simli face ID', exact: true });
                    const assigned = '0196f1a0-0000-7000-8000-0000000000c5';
                    await focusWhenSettled(page, faceId, 'The face ID field');
                    await faceId.fill(assigned);
                    assert.equal(await faceId.inputValue(), assigned);
                    const provider = page.getByRole('combobox', { name: 'Live avatar provider', exact: true });
                    await focusWhenSettled(page, provider, 'Live avatar provider');
                    await page.keyboard.press('Enter');
                    const talkingAvatar = page.getByRole('option', { name: 'Talking Avatar', exact: true });
                    await talkingAvatar.waitFor({ state: 'attached', timeout: 10000 });
                    await focusSettled(page);
                    await page.keyboard.press('End');
                    await talkingAvatar.press('Enter');
                    const avatarId = page.getByRole('textbox', { name: 'Talking Avatar ID', exact: true });
                    await focusWhenSettled(page, avatarId, 'The avatar ID field');
                    await avatarId.fill('ava4');
                    assert.equal(await avatarId.inputValue(), 'ava4');
                    await avatarId.scrollIntoViewIfNeeded();
                    await page.screenshot({ path: path.join(pictures, `talking-avatar-bot-${width}-${theme}.png`) });

                }
                if (['bot-look-ready', 'bot-look-chooser', 'bot-look-missing', 'bot-look-blocked'].includes(name)) {
                    try {
                        await focusSettled(page);
                        // Segmented controls have one tab stop, on the chosen option, and move with arrow keys.
                        await page.getByRole('radio', { name: 'Character', exact: true }).press('ArrowRight');
                        await page.getByRole('button', { name: 'Choose a picture', exact: true }).waitFor({ state: 'attached' });
                        if (name === 'bot-look-ready') {
                            const background = page.getByRole('combobox', { name: 'Background', exact: true });
                            await background.waitFor({ state: 'attached' });
                            const box = await background.boundingBox();
                            assert(box && box.x >= 0 && box.x + box.width <= width + 0.5, `Background fits at ${width} px`);
                            await page.screenshot({ path: path.join(pictures, `bot-picture-background-${width}-${theme}.png`) });
                        }
                        if (name === 'bot-look-missing') {
                            await page.getByRole('link', { name: 'Venice', exact: true }).waitFor({ state: 'attached' });
                        } else if (name === 'bot-look-blocked') {
                            await page.getByText('This server does not allow generating pictures.', { exact: true }).waitFor({ state: 'attached' });
                        } else {
                            await page.getByRole('textbox', { name: 'Description', exact: true }).waitFor({ state: 'attached' });
                            await page.getByRole('button', { name: 'Draw options', exact: true }).waitFor({ state: 'attached' });
                            for (const choice of ['Character', 'Picture']) {
                                const radio = page.getByRole('radio', { name: choice, exact: true });
                                const box = await radio.boundingBox();
                                assert(box && box.x >= 0 && box.x + box.width <= width + 0.5, `${choice} is on the screen at ${width} px`);
                            }
                            const madeWith = page.getByRole('button', { name: 'Made with Sample picture one', exact: true });
                            await madeWith.waitFor({ state: 'attached' });
                            if (name === 'bot-look-chooser') {
                                await madeWith.press('Enter');
                                await page.getByRole('combobox', { name: 'Model', exact: true }).waitFor({ state: 'attached' });
                            }
                        }
                    } catch (cause) {
                        await page.screenshot({ path: path.join(pictures, `${name}-failed-${width}-${theme}.png`) });
                        await fs.writeFile(path.join(pictures, `${name}-failed-${width}-${theme}.txt`),
                            await page.locator('body').ariaSnapshot());
                        throw new Error(`${name}: ${errors.join('\n')}`, { cause });
                    }
                }
                if (name === 'sandbox-terminal') {
                    await page.getByRole('textbox', { name: 'Shell command', exact: true }).waitFor({ state: 'attached' });
                }
                if (name === 'conversation') {
                    await page.getByRole('textbox', { name: 'Message to Sample bot', exact: true }).waitFor({ state: 'attached' });
                    await page.getByText(messages[0].parts[0].text, { exact: true }).first().waitFor({ state: 'attached' });
                    const firstPictureDeadline = Date.now() + 10000;
                    while (concurrentPictureRequests < 2 && Date.now() < firstPictureDeadline) {
                        await new Promise(resolve => setTimeout(resolve, 50));
                    }
                    await page.evaluate(() => new Promise(resolve =>
                        requestAnimationFrame(() => requestAnimationFrame(resolve))));
                    assert.equal(concurrentPictureRequests, 2,
                        'Only two conversation pictures should read from the server together.');
                    heldConcurrentPictures.splice(0).forEach(release => release());
                    const backlogDeadline = Date.now() + 10000;
                    while (concurrentPictureRequests < concurrentPictures.length && Date.now() < backlogDeadline) {
                        await new Promise(resolve => setTimeout(resolve, 50));
                    }
                    assert.equal(concurrentPictureRequests, concurrentPictures.length,
                        'The queued conversation pictures should start after the first pair finishes.');
                    assert.equal(activeConcurrentPictureRequests, 2,
                        'The drained picture backlog should keep both request slots busy.');
                    assert.equal(maxConcurrentPictureRequests, 2,
                        'The picture request limit should hold while the backlog drains.');
                    heldConcurrentPictures.splice(0).forEach(release => release());
                    for (const file of concurrentPictures) {
                        await checkSingleInlinePicture(page, file);
                    }
                    const retryDeadline = Date.now() + 10000;
                    while (retryPictureRequests < 2 && Date.now() < retryDeadline) {
                        await new Promise(resolve => setTimeout(resolve, 50));
                    }
                    assert.equal(retryPictureRequests, 2, 'A busy picture preview should be retried once.');
                    await page.locator('[role="img"][aria-label="sample-retry.png"]')
                        .waitFor({ state: 'attached', timeout: 10000 });
                    const exhaustedDeadline = Date.now() + 10000;
                    while (exhaustedPictureRequests < 2 && Date.now() < exhaustedDeadline) {
                        await new Promise(resolve => setTimeout(resolve, 50));
                    }
                    assert.equal(exhaustedPictureRequests, 2, 'A busy picture preview should retry only once.');
                    await shown(page, 'This picture could not be shown. Press to try again.')
                        .waitFor({ state: 'attached', timeout: 10000 });
                }
                if (Object.hasOwn(headerNames, name)) {
                    await checkConversationHeader(page, headerNames[name], width);
                    await page.emulateMedia({ reducedMotion: 'reduce' });
                }
                if (name === 'appearance') {
                    await checkAppearance(page, width, theme);
                }
                if (name === 'conversation-panels') {
                    await checkWorkspacePanels(page, width, theme);
                }
                if (name === 'conversation-preferences') {
                    await checkChatPreferences(page, width, theme);
                }
                if (name === 'conversation-jump') {
                    await checkJumpToLatest(page, width, theme);
                }
                if (name === 'conversation-approval' && !sharedCardsOnly) {
                    await page.getByRole('button', { name: 'Approve', exact: true }).first().waitFor({ state: 'attached', timeout: 20000 });
                }
                if (name.startsWith('model-sign-in-')) {
                    await page.evaluate(() => { window.open = () => null; });
                    await page.getByRole('button', { name: 'Continue with Sample', exact: true })
                        .dispatchEvent('click');
                    if (name === 'model-sign-in-waiting') {
                        await waitForShown(page, 'Finish signing in in your browser.');
                        await page.getByRole('link', { name: 'auth.example.test/authorize', exact: true })
                            .waitFor({ state: 'visible', timeout: 10000 });
                    } else if (name === 'model-sign-in-code') {
                        await waitForShown(page, 'Enter this code at auth.example.test/device:');
                        await page.getByRole('button', { name: 'Copy code', exact: true })
                            .waitFor({ state: 'visible', timeout: 10000 });
                    } else if (name === 'model-sign-in-cancelled' || name === 'model-sign-in-already-finishing') {
                        await waitForShown(page, 'Enter this code at auth.example.test/device:');
                        await page.getByRole('button', { name: 'Cancel', exact: true }).dispatchEvent('click');
                        await waitForShown(page, name === 'model-sign-in-cancelled'
                            ? 'Sign-in was cancelled.'
                            : 'This sign-in already ended or is finishing. Check Models for the result.');
                        assert.equal(modelSignInCancels, 1, 'Cancelling a code must send one DELETE request.');
                    } else if (name === 'model-sign-in-expired') {
                        await waitForShown(page, 'The code ran out.');
                        await page.getByRole('button', { name: 'Get a new code', exact: true })
                            .waitFor({ state: 'visible', timeout: 10000 });
                    } else {
                        await waitForShown(page, 'Sign in in your browser, then paste the code it shows.');
                        await page.getByRole('link', { name: 'auth.example.test/authorize', exact: true })
                            .waitFor({ state: 'visible', timeout: 10000 });
                        if (name === 'model-sign-in-paste-refused') {
                            const code = page.getByRole('textbox', { name: 'Code', exact: true });
                            const sampleCode = 'sample-refused-code';
                            const finishPath = `/api/spaces/${spaceId}/model-connections/sign-in/${modelSignInAttemptId}/finish`;
                            const [finished] = await Promise.all([
                                page.waitForResponse(response => response.request().method() === 'POST'
                                    && new URL(response.url()).pathname === finishPath, { timeout: 10000 }),
                                (async () => {
                                    await code.focus();
                                    await page.keyboard.type(sampleCode);
                                    await page.keyboard.press('Enter');
                                })(),
                            ]);
                            assert.equal(finished.request().postDataJSON()?.query, sampleCode);
                            assert.equal(finished.status(), 400, 'The provider fixture must refuse the pasted code.');
                            await waitForShown(page, 'That code did not work. Copy it again from the browser page.');
                            assert.equal(modelSignInFinishes, 1,
                                'Submitting a pasted code must send one finish request.');
                        }
                    }
                }
                if (name === 'share-empty') {
                    await page.getByText('Nothing is waiting to be shared. Share text or a file to DroverHand from another app.', { exact: true })
                        .waitFor({ state: 'attached' });
                }
                if (name === 'usage') {
                    await page.getByRole('link', { name: 'Sample bot', exact: true }).waitFor({ state: 'attached' });
                }
                if (name === 'tools-empty') {
                    await page.getByRole('heading', { name: 'No tool server yet', exact: true }).waitFor({ state: 'attached' });
                }
                if (name === 'tools' || name === 'tools-review') {
                    await page.getByText('Sample tools', { exact: true }).waitFor({ state: 'attached' });
                    await page.getByRole('button', { name: 'More for Sample tools', exact: true }).waitFor({ state: 'attached' });
                }
                if (name === 'tools-review') {
                    await page.getByRole('button', { name: 'Accept the change to Sample tool', exact: true }).waitFor({ state: 'attached' });
                    await waitForShown(page, 'Uses a header. 1 tool, 1 to review.');
                    for (const text of ['Sample tool', 'Reviewed', 'Sample original description', 'Now', 'Sample changed description']) {
                        await waitForShown(page, text);
                        assert.equal(await shown(page, text).count(), 1, 'A tool comparison shows unchanged fields only once.');
                    }
                }
                if (name === 'tools-add') {
                    await page.getByRole('button', { name: 'Add a tool server', exact: true }).dispatchEvent('click');
                    await page.getByRole('heading', { name: 'Add a tool server', exact: true }).waitFor({ state: 'attached' });
                }
                if (name === 'phone') {
                    await page.getByRole('heading', { name: 'No phone provider yet', exact: true }).waitFor({ state: 'attached' });
                    await page.getByRole('button', { name: 'Connect a phone provider', exact: true }).waitFor({ state: 'attached' });
                }
                if (name === 'phone-connected') {
                    await page.getByText('Bland', { exact: true }).waitFor({ state: 'attached' });
                    await page.getByText('Place a phone call', { exact: true }).waitFor({ state: 'attached' });
                    await page.getByRole('button', { name: 'More for Bland', exact: true }).waitFor({ state: 'attached' });
                }
                if (name === 'phone-off') {
                    await page.getByText('Phone calls are turned off on this server.', { exact: true }).waitFor({ state: 'attached' });
                }
                if (name === 'extensions') {
                    await page.getByRole('heading', { name: 'Tool server: Sample helpdesk', exact: true })
                        .waitFor({ state: 'attached', timeout: 5000 });
                    await page.getByRole('button', { name: 'Remove Sample studio', exact: true }).waitFor({ state: 'attached', timeout: 5000 });
                }
                if (name === 'projects-empty') {
                    await page.getByRole('heading', { name: 'No project yet', exact: true }).waitFor({ state: 'attached', timeout: 5000 });
                }
                if (name === 'projects-failed') {
                    await page.getByRole('heading', { name: 'DroverHand could not load the projects', exact: true }).waitFor({ state: 'attached', timeout: 5000 });
                    await page.getByRole('button', { name: 'Try again', exact: true }).waitFor({ state: 'attached', timeout: 5000 });
                }
                if (name === 'projects') {
                    await page.getByRole('link', { name: 'Weekly', exact: true }).waitFor({ state: 'attached', timeout: 5000 });
                    await page.getByRole('button', { name: 'New project', exact: true }).waitFor({ state: 'attached', timeout: 5000 });
                    assert.equal(await page.getByRole('textbox', { name: 'Name', exact: true }).count(), 0,
                        'the projects list must not hold a field until New project is pressed');
                }
                if (name === 'project-loading') {
                    await page.getByLabel('Loading the project.', { exact: true }).waitFor({ state: 'attached', timeout: 5000 });
                }
                if (name === 'project-failed') {
                    await page.getByRole('button', { name: 'Try again', exact: true }).waitFor({ state: 'attached', timeout: 5000 });
                }
                if (name === 'project-missing') {
                    await page.getByRole('link', { name: 'Back to projects', exact: true }).first().waitFor({ state: 'attached', timeout: 5000 });
                }
                if (name === 'project' || name === 'project-member') {
                    const moveHere = page.getByRole('button', { name: 'Move a conversation here', exact: true });
                    await moveHere.waitFor({ state: 'attached', timeout: 5000 });
                    await page.getByRole('button', { name: 'Chat with Sample bot', exact: true }).waitFor({ state: 'visible' });
                    await page.screenshot({ path: path.join(pictures, `project-chats-${width}-${theme}.png`) });
                    await page.getByRole('tab', { name: 'Chats', exact: true }).press('End');
                    await page.getByRole('heading', { name: 'Instructions', exact: true }).waitFor({ state: 'attached', timeout: 5000 });
                    await page.getByRole('heading', { name: 'Project bots', exact: true }).waitFor({ state: 'attached', timeout: 5000 });
                    await page.getByRole('tab', { name: 'Brief', exact: true }).press('ArrowLeft');
                    await page.getByRole('button', { name: 'Download brief.txt', exact: true }).waitFor({ state: 'attached', timeout: 5000 });
                    await page.getByRole('tab', { name: 'Files (1)', exact: true }).press('Home');
                    await moveHere.waitFor({ state: 'attached', timeout: 5000 });
                    assert.equal(await page.getByRole('textbox', { name: 'Name', exact: true }).count(), 0,
                        'a project reads before it edits, so no field is on the page');
                }
                if (name === 'conversation-load-failed') {
                    await page.getByRole('heading', { name: 'DroverHand could not load this conversation', exact: true })
                        .waitFor({ state: 'attached', timeout: 5000 });
                    await page.getByRole('button', { name: 'Try again', exact: true }).waitFor({ state: 'attached', timeout: 5000 });
                    assert.equal(await page.getByText('No messages yet.', { exact: false }).count(), 0,
                        'a conversation that was never read must not say nothing was said');
                    // Uno's hidden text box carries no disabled attribute, so ask the field itself: it takes no text.
                    const field = page.getByRole('textbox', { name: 'Message to Sample bot', exact: true });
                    await field.press('X');
                    assert.equal(await field.inputValue(), '', 'the field is disabled while the state is shown');
                    const waitingField = page.getByRole('textbox', {
                        name: 'Message to Sample bot', exact: true,
                        description: /^Available when the conversation has loaded\.$/,
                    });
                    await waitingField.waitFor({ state: 'attached', timeout: 5000 });
                }
                if (name === 'model-catalog') {
                    await checkModelCatalog(page, width, theme);
                }
                if (name === 'models') {
                    await checkRuleChecks(page, width, theme, finishDecisionTest);
                }
                if (name === 'bot-initiative') {
                    await page.getByRole('heading', { name: 'Initiative for Sample bot', exact: true })
                        .waitFor({ state: 'attached', timeout: 10000 });
                    await page.getByRole('button', { name: 'See the game plan', exact: true }).dispatchEvent('click');
                    await page.getByText('Sample goal 45', { exact: true }).waitFor({ state: 'attached', timeout: 10000 });
                    assert.equal(await page.getByRole('button', { name: 'Show earlier entries', exact: true }).count(), 0);
                    assert.equal(await page.getByRole('button', { name: 'Show later entries', exact: true }).count(), 0);
                    await page.getByText('Nothing needed you today', { exact: true }).waitFor({ state: 'attached', timeout: 10000 });
                }
                if (name === 'conversation-outreach') {
                    const labels = page.locator('[aria-label="On its own"]');
                    await labels.first().waitFor({ state: 'attached', timeout: 20000 });
                    assert.equal(await labels.count(), 3, 'Each message the bot wrote on its own carries the small label.');
                    assert.equal(await page.getByRole('button', { name: 'Stop reminding me about this topic', exact: true }).count(), 1,
                        'Only the open loop offers to stop reminding.');
                    const reviewApproval = page.getByRole('button', { name: 'Open side chat', exact: true });
                    await reviewApproval.waitFor({ state: 'visible', timeout: 10000 });
                    const draftText = page.locator('[data-uno-standalone-text="true"]')
                        .filter({ hasText: outreachMessages.at(-1).parts[0].text });
                    await draftText.waitFor({ state: 'visible', timeout: 10000 });
                    await page.getByText(outreachArguments, { exact: true }).waitFor({ state: 'visible', timeout: 10000 });
                    await page.getByRole('button', { name: 'Approve', exact: true }).waitFor({ state: 'visible' });
                    await page.getByRole('button', { name: 'Deny', exact: true }).waitFor({ state: 'visible' });
                    const [textBounds, actionBounds] = await Promise.all([draftText.boundingBox(), reviewApproval.boundingBox()]);
                    assert.ok(textBounds && actionBounds && Math.abs(actionBounds.x - textBounds.x) < 2,
                        'The approval action shares the message bubble’s left inset.');
                    await page.screenshot({ path: path.join(pictures, `conversation-outreach-open-${width}-${theme}.png`) });
                    await page.getByRole('button', { name: 'Ask for fewer messages like this', exact: true }).first().dispatchEvent('click');
                    await page.getByRole('button', { name: 'Less of this, chosen. Press to take it back', exact: true })
                        .waitFor({ state: 'attached', timeout: 10000 });
                    await page.getByRole('button', { name: 'Not now: do not raise this again unless it changes', exact: true }).dispatchEvent('click');
                    await page.getByText('Not raised again unless it changes', { exact: true }).waitFor({ state: 'attached', timeout: 10000 });
                    assert.deepEqual(outreachAnswers.map(answer => answer.address.split('/outreach/')[1]), ['feedback', 'dismiss'],
                        'Each press records one answer.');
                    assert.equal(outreachAnswers[0].sent.feedback, 'less_of_this');
                    assert.equal(outreachAnswers[1].sent.stopReminding, false);
                    await page.screenshot({ path: path.join(pictures, `conversation-outreach-answered-${width}-${theme}.png`) });
                    const decisionsBeforeReview = approvalDecisions.length;
                    // Invoke the accessibility action. The canvas may still be laying out after the feedback cards change.
                    await reviewApproval.dispatchEvent('click');
                    await page.waitForURL(`${origin}/talk/${botId}/side/${outreachDraftThreadId}`, { timeout: 10000 });
                    const side = page.getByRole('region', { name: 'Side chats with Sample bot', exact: true });
                    await side.getByRole('button', { name: 'Approve', exact: true })
                        .waitFor({ state: 'visible', timeout: 15000 });
                    await page.getByRole('link', { name: 'Close side chat', exact: true }).waitFor({ state: 'visible', timeout: 10000 });
                    assert.equal(approvalDecisions.length, decisionsBeforeReview, 'Opening a side chat does not approve the tool call.');
                    await page.screenshot({ path: path.join(pictures, `conversation-outreach-review-${width}-${theme}.png`) });
                    await page.goto(`${origin}/talk/${botId}`);
                    await page.locator('.uno-loader').waitFor({ state: 'hidden', timeout: 60000 });
                    const approved = theme === 'dark';
                    const main = page.getByRole('main');
                    const answer = main.getByRole('button', { name: approved ? 'Approve' : 'Deny', exact: true });
                    await answer.waitFor({ state: 'visible' });
                    await focusSettled(page);
                    const [decision] = await Promise.all([
                        page.waitForResponse(response => response.request().method() === 'POST'
                            && new URL(response.url()).pathname === `/api/spaces/${spaceId}/tool-calls/${outreachCallId}/decision`),
                        answer.dispatchEvent('click'),
                    ]);
                    assert(decision.ok());
                    await page.getByText(approved ? 'Approved' : 'Denied', { exact: true }).waitFor({ state: 'visible' });
                    assert.deepEqual(approvalDecisions.slice(decisionsBeforeReview), [{ toolCallId: outreachCallId, approved }]);
                    await page.screenshot({ path: path.join(pictures, `conversation-outreach-decision-${width}-${theme}.png`) });
                    await page.goto(`${origin}/talk/${botId}/side/${outreachDraftThreadId}`);
                    await page.locator('.uno-loader').waitFor({ state: 'hidden', timeout: 60000 });
                    const outcome = side.getByRole('button', { name: approved ? /Approved · Running/ : /You declined/ });
                    await outcome.waitFor({ state: 'visible' });
                    await side.getByRole('button', { name: 'Approve', exact: true }).waitFor({ state: 'hidden' });
                }
                if (name === 'rule-checks-loading') {
                    await waitForShown(page, 'Loading rule checks.');
                }
                if (name === 'instructions' || name === 'instructions-member') {
                    const style = page.getByRole('textbox', { name: 'How bots write to you', exact: true });
                    await style.waitFor({ state: 'attached', timeout: 10000 });
                    assert.equal(await style.inputValue(), outputStyle.text);
                    await page.getByRole('button', { name: 'Save changes', exact: true }).waitFor({ state: 'attached' });
                    if (name === 'instructions') {
                        await page.getByRole('button', { name: 'Move Sample tone down', exact: true }).waitFor({ state: 'attached' });
                        await page.getByRole('button', { name: 'Remove Sample closed day', exact: true }).waitFor({ state: 'attached' });
                        await page.getByRole('button', { name: 'Add a block', exact: true }).waitFor({ state: 'attached' });
                    } else {
                        await waitForShown(page, 'Owners and admins change the space\'s instructions. You can read them.');
                        await waitForShown(page, 'Sample tone');
                        assert.equal(await page.getByRole('button', { name: 'Add a block', exact: true }).count(), 0);
                        assert.equal(await page.getByRole('button', { name: 'Remove Sample tone', exact: true }).count(), 0);
                    }
                }
                if (name === 'rules' || name === 'rules-member') {
                    if (name === 'rules') {
                        await waitForShown(page, 'Rules for all bots');
                        await waitForShown(page, 'Off for 1 bot');
                        await page.getByRole('button', { name: 'Remove the rule Sample: ask before anything that writes', exact: true })
                            .waitFor({ state: 'attached', timeout: 10000 });
                        const asked = rulesSeen.slice(rulesBefore);
                        assert.ok(asked.length > 0 && !asked.some(line => line.includes('/bots/')), `rules: ${asked.join(' | ')}`);
                    } else {
                        await waitForShown(page, 'Owners and admins write the rules for all bots. Each bot\'s Rules section lists the ones it follows.');
                        assert.equal(await page.getByRole('button', { name: 'Remove the rule Sample: ask before anything that writes', exact: true }).count(), 0);
                        const asked = rulesSeen.slice(rulesBefore);
                        assert.ok(!asked.some(line => line.endsWith(`/spaces/${spaceId}/rules`)), `rules: ${asked.join(' | ')}`);
                    }
                }
                if (name.startsWith('bot-defaults')) {
                    await page.getByRole('combobox', { name: 'Model', exact: true }).waitFor({ state: 'attached', timeout: 10000 });
                    await waitForShown(page, 'Choose what a new bot in this space starts with, whoever makes it. Bots already here keep their settings unless you apply a default to them or lock one below what they have.');
                    if (name === 'bot-defaults-member') {
                        await waitForShown(page, 'Owners and admins change the bot defaults. You can read them.');
                        assert.equal(await page.getByRole('button', { name: 'Save changes', exact: true }).count(), 0);
                    } else {
                        await page.getByRole('button', { name: 'Save changes', exact: true }).waitFor({ state: 'attached' });
                    }
                    if (name === 'bot-defaults-apply') {
                        await page.getByRole('button', { name: 'Apply to all bots: Memory', exact: true }).dispatchEvent('click');
                        await page.getByRole('button', { name: 'Change 2 bots', exact: true }).waitFor({ state: 'attached', timeout: 10000 });
                        await waitForShown(page, 'Sample helper');
                        assert.equal(await page.getByRole('button', { name: 'Save changes', exact: true }).count(), 0, 'one primary action while the list is open');
                    }
                    if (name === 'bot-defaults-lock') {
                        // A save that locks a default below what a bot has lists that bot first, and saves only on the confirm.
                        const steps = page.getByLabel('Model calls per run', { exact: true });
                        await steps.waitFor({ state: 'visible' });
                        await steps.fill('');
                        await steps.fill('20');
                        const save = page.getByRole('button', { name: 'Save changes', exact: true });
                        await save.and(page.getByRole('button', { disabled: false })).waitFor({ state: 'visible' });
                        await save.dispatchEvent('click');
                        await page.getByRole('button', { name: 'Save and change 1 bot', exact: true }).waitFor({ state: 'attached', timeout: 10000 });
                        await waitForShown(page, 'Becomes: Remembers nothing; Own sandbox, no network');
                        await waitForShown(page, 'A default a bot may not loosen is a ceiling. Saving brings these bots down to it, and a bot whose sandbox changes gets a new one.');
                        assert.equal(await page.getByRole('button', { name: 'Save changes', exact: true }).count(), 0, 'one primary action while the list is open');
                        // The list sits where Save was, at the foot of the page, so the picture is taken there.
                        const viewport = page.viewportSize();
                        await page.mouse.move(viewport.width / 2, viewport.height / 2);
                        for (let step = 0; step < 8; step++) {
                            await page.mouse.wheel(0, 1200);
                            await page.waitForTimeout(150);
                        }
                    }
                }
                if (name === 'bot-new-defaults') {
                    // A new bot starts from the space's defaults: memory is on, and every section says it is the default.
                    await page.getByRole('button', { name: /^Memory, /, exact: false }).first().dispatchEvent('click');
                    await waitForShown(page, 'Space default');
                    assert.equal(await page.getByRole('button', { name: 'Use the space default: memory', exact: true }).count(), 0);
                }
                if (name === 'bot-editor-defaults') {
                    await page.getByRole('button', { name: 'Use the space default: memory', exact: true }).waitFor({ state: 'attached', timeout: 10000 });
                    await waitForShown(page, "This bot's own");
                }
                if (name === 'approvals' || name === 'approvals-member') {
                    await page.getByRole('combobox', { name: 'Approvals for all bots', exact: true }).waitFor({ state: 'attached', timeout: 10000 });
                    await waitForShown(page, 'A tool set to Ask runs without asking, unless it sends or posts outside the space, costs money, deletes, uses the bot\'s computer, or sets up routines or rules. Routines and delegated work run the rest with nobody present.');
                    if (name === 'approvals') {
                        await page.getByRole('button', { name: 'Save changes', exact: true }).waitFor({ state: 'attached' });
                    } else {
                        await waitForShown(page, 'Owners and admins change the approval level. You can read it.');
                        assert.equal(await page.getByRole('button', { name: 'Save changes', exact: true }).count(), 0);
                    }
                }
                if (name.startsWith('routines')) {
                    if (name === 'routines') {
                        await page.getByRole('heading', { name: 'Today', exact: true }).waitFor({ state: 'attached', timeout: 10000 });
                        await page.getByRole('heading', { name: 'Tomorrow', exact: true }).waitFor({ state: 'attached', timeout: 10000 });
                        await waitForShown(page, 'Sample check for overdue invoices.');
                        await waitForShown(page, 'Loading more routines.');
                        assert.equal(await page.getByRole('button', { name: 'Load more routines', exact: true }).count(), 0);
                        await page.getByRole('button', { name: 'Turned off', exact: true }).waitFor({ state: 'attached' });
                        releaseRoutinesPage();
                        await page.getByRole('button', { name: 'Turned off, 2 routines', exact: true }).waitFor({ state: 'attached' });
                        await waitForShown(page, 'Sample check for overdue invoices.');
                        assert.equal(await page.getByRole('button', { name: 'Turn off', exact: true }).count(), 0, 'an owner changes routines in the bot editor');
                    } else if (name === 'routines-member') {
                        await waitForShown(page, 'These routines run as you. You can turn one off.');
                        assert.ok(await page.getByRole('button', { name: /^Turn off/ }).count() > 0);
                    } else if (name === 'routines-empty') {
                        await waitForShown(page, 'A routine sends a bot a message on a schedule. Add one in a bot\'s settings, under Routines.');
                    } else {
                        await page.getByRole('button', { name: 'Try again', exact: true }).waitFor({ state: 'attached', timeout: 10000 });
                    }
                }
                if (name === 'computers' || name.startsWith('computers-')) {
                    await waitForShown(page, 'See which of your computers a bot can work on, and add or remove one.');
                    if (name === 'computers-empty') {
                        await waitForShown(page, 'No computers yet. Add one to let a bot work in a folder on it.');
                        await page.getByRole('button', { name: 'Add a computer', exact: true }).waitFor({ state: 'attached' });
                    } else if (name === 'computers-loading') {
                        await waitForShown(page, 'Loading your computers.');
                    } else if (name === 'computers-failed') {
                        await waitForShown(page, 'Drover could not load your computers.');
                        await page.getByRole('button', { name: 'Try again', exact: true }).waitFor({ state: 'attached' });
                    } else if (name === 'computers') {
                        await page.getByRole('heading', { name: 'Sample laptop', exact: true }).waitFor({ state: 'attached', timeout: 10000 });
                        // The laptop and the phone are both connected.
                        await shown(page, 'Connected').nth(1).waitFor({ state: 'attached', timeout: 10000 });
                        await waitForShown(page, '~/projects/sample-site');
                        await waitForShown(page, 'Routines allowed');
                        await page.getByRole('heading', { name: 'Sample desktop', exact: true }).waitFor({ state: 'attached' });
                        await waitForShown(page, 'Last seen 2 hours ago');
                        await waitForShown(page, 'Shared conversations allowed');
                        await page.getByRole('button', { name: 'Remove Sample laptop', exact: true }).waitFor({ state: 'attached' });
                        await page.getByRole('button', { name: 'Remove Sample desktop', exact: true }).waitFor({ state: 'attached' });
                        // A phone offers no folders and says where its screen's tools are turned on.
                        await page.getByRole('heading', { name: 'Sample phone', exact: true }).waitFor({ state: 'attached' });
                        await waitForShown(page, 'Offers its screen to bots.');
                        await waitForShown(page, 'A bot can use it once its tools under "Your computers" are on. Open the bot, then Tools.');
                        const openBots = page.getByRole('link', { name: 'Open your bots', exact: true });
                        await openBots.first().waitFor({ state: 'attached' });
                        const browserHeading = page.getByRole('heading', { name: 'Sample browser', exact: true });
                        await browserHeading.waitFor({ state: 'attached' });
                        await showOnCanvas(page, browserHeading, 80);
                        await waitForShown(page, 'Every bot is eligible for this browser.');
                        await waitForShown(page, 'A bot also needs "Use my browser" set to Ask or Allow under Tools > Your computers. Start in a private chat with the bot.');
                        assert.equal(await openBots.count(), 2, 'The phone and browser each have one Open your bots link.');
                        assert.equal(await page.getByText('No folders shared yet.', { exact: true }).count(), 0,
                            'The phone and browser offer no folders, so neither says anything about them.');
                        // Every card says which bots can use it, and how to change that.
                        // The laptop and phone are open to every bot; the browser states eligibility separately.
                        await shown(page, 'Every bot can use it.').nth(1).waitFor({ state: 'attached', timeout: 10000 });
                        await waitForShown(page, 'Only Sample bot can use it.');
                        await page.getByRole('button', { name: 'Choose the bots that can use Sample desktop', exact: true }).waitFor({ state: 'attached' });
                        await showOnCanvas(
                            page,
                            page.getByRole('button', { name: 'Remove Sample browser', exact: true }),
                            80);
                    } else if (name === 'computers-bots') {
                        // The sheet opens with every bot allowed; the switch reveals the bots to tick, and Save sends both.
                        computerBotsSaved = [];
                        const choose = page.getByRole('button', { name: 'Choose the bots that can use Sample laptop', exact: true });
                        await choose.waitFor({ state: 'attached', timeout: 10000 });
                        await choose.press('Enter');
                        await page.getByRole('heading', { name: 'Bots that can use Sample laptop', exact: true }).waitFor({ state: 'attached', timeout: 10000 });
                        await waitForShown(page, 'Every bot can use this computer once its tools under "Your computers" are on. Turn this on to choose which.');
                        const only = page.getByLabel('Only bots I choose', { exact: true });
                        await only.waitFor({ state: 'attached', timeout: 10000 });
                        await only.press('Space');
                        await waitForShown(page, 'Only the bots you tick can use this computer. A bot that hands work to another does not pass its place on: tick each one.');
                        const tick = page.getByLabel('Sample helper', { exact: true });
                        await tick.waitFor({ state: 'attached', timeout: 10000 });
                        await tick.press('Space');
                        await page.getByLabel('Sample bot', { exact: true }).waitFor({ state: 'attached' });
                        await page.getByRole('button', { name: 'Save', exact: true }).waitFor({ state: 'attached' });
                        assert.equal(computerBotsSaved.length, 0, 'Nothing is sent before Save.');
                    } else if (name === 'computers-browser-bots') {
                        const choose = page.getByRole('button', { name: 'Choose the bots that can use Sample browser', exact: true });
                        await choose.waitFor({ state: 'attached', timeout: 10000 });
                        await choose.press('Enter');
                        await page.getByRole('heading', { name: 'Bots that can use Sample browser', exact: true }).waitFor({ state: 'attached', timeout: 10000 });
                        await waitForShown(page, 'Every bot is eligible. Each also needs "Use my browser" set to Ask or Allow under Tools > Your computers. Start in a private chat with the bot.');
                        const only = page.getByLabel('Only bots I choose', { exact: true });
                        await only.waitFor({ state: 'attached', timeout: 10000 });
                        await only.press('Space');
                        await waitForShown(page, 'Only the bots you tick are eligible. Each also needs "Use my browser" set to Ask or Allow under Tools > Your computers. Start in a private chat with the bot.');
                        await page.getByLabel('Sample bot', { exact: true }).waitFor({ state: 'attached' });
                        await page.getByRole('button', { name: 'Save', exact: true }).waitFor({ state: 'attached' });
                    } else if (name === 'computers-adding') {
                        const add = page.getByRole('button', { name: 'Add a computer', exact: true });
                        await add.waitFor({ state: 'attached', timeout: 10000 });
                        await add.press('Enter');
                        await page.getByRole('button', { name: 'Copy the command', exact: true }).waitFor({ state: 'attached', timeout: 10000 });
                        await waitForShown(page, `Pairing command: drover-connector ${origin} SAMP-LE12-CODE`);
                        await waitForShown(page, 'Run this on that computer, in the folder to share. The code works once, for 10 minutes.');
                        await waitForShown(page, "What a bot reads or prints there is sent to this server and to the bot's model.");
                    } else if (name === 'computers-expired') {
                        const add = page.getByRole('button', { name: 'Add a computer', exact: true });
                        await add.waitFor({ state: 'attached', timeout: 10000 });
                        await add.press('Enter');
                        await waitForShown(page, 'That code has run out. Add the computer again for a new one.');
                    }
                }
                if (name === 'bot-editor-space-adds') {
                    await waitForShown(page, 'What the space adds');
                    await waitForShown(page, 'Sample tone');
                    // A switch is named by its label and the sentence under it.
                    const ignore = page.getByLabel(
                        'Ignore the space\'s instructions, This bot will not read the blocks above. Each person\'s style still applies.',
                        { exact: true });
                    await ignore.waitFor({ state: 'attached', timeout: 10000 });
                    await ignore.scrollIntoViewIfNeeded();
                }
                if (name === 'rule-checks-member' || name === 'rule-checks-off') {
                    if (name === 'rule-checks-member') await checkDecisionSummary(page);
                    else await waitForShown(page, 'Rule checks are turned off on this server.');
                    for (const action of ['Connect a decision model', 'Test', 'Replace key', 'Disconnect']) {
                        assert.equal(await page.getByRole('button', { name: action, exact: true }).count(), 0);
                    }
                }
                if (name === 'voice-nothing') {
                    await waitForShown(page, 'Voice needs a speech model.');
                    await page.getByRole('link', { name: 'Connect one', exact: true }).waitFor({ state: 'attached', timeout: 5000 });
                }
                if (name === 'voice') {
                    for (const row of ['Listens with', 'Speaks with', 'Live calls with']) {
                        await page.getByRole('combobox', { name: row, exact: true }).waitFor({ state: 'attached', timeout: 10000 });
                    }
                    for (const name of ['Play a sample', 'Play a live voice sample']) {
                        await page.getByRole('button', { name, exact: true }).waitFor({ state: 'attached', timeout: 5000 });
                    }
                    const disclosure = page.getByRole('button', { name: /^Talking Avatar live avatars/ });
                    await disclosure.press('Enter');
                    await waitForShown(page, 'Loading Talking Avatar connection.');
                    await showOnCanvas(page, disclosure);
                    await page.screenshot({ path: path.join(pictures, `talking-avatar-loading-${width}-${theme}.png`) });
                    releaseAvatarSettings();

                    const key = page.getByLabel('Talking Avatar API key', { exact: true });
                    const connect = page.getByRole('button', { name: 'Connect Talking Avatar', exact: true });
                    await key.waitFor({ state: 'visible' });
                    await key.scrollIntoViewIfNeeded();
                    await page.screenshot({ path: path.join(pictures, `talking-avatar-disconnected-${width}-${theme}.png`) });
                    await key.fill('sample-rejected-key');
                    await connect.and(page.getByRole('button', { disabled: false })).waitFor({ state: 'visible' });
                    await focusSettled(page);
                    await connect.press('Enter');
                    await waitForShown(page, 'Talking Avatar rejected the API key. Check it in your Talking Avatar account.');
                    await page.screenshot({ path: path.join(pictures, `talking-avatar-error-${width}-${theme}.png`) });

                    await disclosure.press('Enter');
                    await key.waitFor({ state: 'hidden' });
                    await disclosure.press('Enter');
                    await key.waitFor({ state: 'visible' });
                    assert.equal(await key.inputValue(), '');
                    await key.fill('sample-accepted-avatar-key');
                    await connect.and(page.getByRole('button', { disabled: false })).waitFor({ state: 'visible' });
                    await focusSettled(page);
                    const saving = page.waitForRequest(request => request.method() === 'PUT'
                        && new URL(request.url()).pathname.endsWith('/voice/talking-avatar/key'));
                    await connect.press('Enter');
                    assert.equal((await saving).postDataJSON().apiKey, 'sample-accepted-avatar-key');
                    const disconnect = page.getByRole('button', { name: 'Disconnect Talking Avatar', exact: true });
                    await disconnect.waitFor({ state: 'visible' });
                    assert.equal(await key.inputValue(), '');
                    await disconnect.scrollIntoViewIfNeeded();
                    await page.screenshot({ path: path.join(pictures, `talking-avatar-connected-${width}-${theme}.png`) });
                    const disconnecting = page.waitForResponse(response => response.request().method() === 'DELETE'
                        && new URL(response.url()).pathname.endsWith('/voice/talking-avatar/key'));
                    await clickOnCanvas(page, disconnect);
                    assert((await disconnecting).ok());
                    await connect.waitFor({ state: 'visible' });
                }
                if (name.startsWith('sentence-rule')) {
                    const sentence = 'Always ask me before sending an email.';
                    const read = `Before a tool that changes something: "${sentence}" Asks you. (judged, not guaranteed)`;
                    if (name === 'sentence-rule-no-model') {
                        await page.getByRole('link', { name: 'To write rules as sentences, connect a decision model.', exact: true })
                            .waitFor({ state: 'visible', timeout: 15000 });
                        assert.equal(await page.getByRole('textbox', { name: 'Write a rule', exact: true }).count(), 0);
                    } else if (name === 'sentence-rule-off') {
                        await waitForShown(page, 'Rules written as a sentence are turned off on this server.');
                        assert.equal(await page.getByRole('textbox', { name: 'Write a rule', exact: true }).count(), 0);
                    } else if (name === 'sentence-rule' || name === 'sentence-rule-preview' || name === 'sentence-rule-unread') {
                        const field = page.getByRole('textbox', { name: 'Write a rule', exact: true });
                        await field.waitFor({ state: 'visible', timeout: 15000 });
                        if (name !== 'sentence-rule') {
                            await field.fill(sentence);
                            // Add reads the field itself. The check clicks Add and does not press Enter.
                            await page.getByRole('button', { name: 'Add', exact: true }).dispatchEvent('click');
                            await page.getByRole('button', { name: 'Save rule', exact: true }).waitFor({ state: 'visible', timeout: 15000 });
                            await page.getByText(read, { exact: true }).waitFor({ state: 'visible', timeout: 15000 });
                            if (name === 'sentence-rule-unread') {
                                await page.getByText('The reading could not be made.', { exact: true }).waitFor({ state: 'visible', timeout: 15000 });
                            }
                        }
                    } else if (name === 'sentence-rule-reply') {
                        const field = page.getByRole('textbox', { name: 'Write a rule', exact: true });
                        await field.waitFor({ state: 'visible', timeout: 15000 });
                        await field.fill(sentence);
                        rulesSeen.length = 0;
                        await page.getByRole('button', { name: 'Add', exact: true }).dispatchEvent('click');
                        const replyRead = `Before the bot replies: "${sentence}" Holds the bot to it. (judged, not guaranteed)`;
                        const save = page.getByRole('button', { name: 'Save rule', exact: true });
                        await save.waitFor({ state: 'visible', timeout: 15000 });
                        await page.getByText(replyRead, { exact: true }).waitFor({ state: 'visible', timeout: 15000 });
                        // Enter presses Save. A canvas click runs only when Enter does not send the save.
                        // Only one of the two may run: a second save is no longer the first reply rule, and the
                        // note would be cleared.
                        try {
                            await save.press('Enter', { timeout: 8000 });
                        } catch {
                            if (!rulesSeen.some(line => line.startsWith('POST ') && line.endsWith('/rules'))) {
                                await clickOnCanvas(page, save);
                            }
                        }
                        const whole = "Sample bot's replies will appear whole, not word by word, while this rule is on.";
                        try {
                            await page.getByText(whole, { exact: true }).waitFor({ state: 'visible', timeout: 15000 });
                        } catch (error) {
                            const tree = await page.locator('#uno-semantics-root').innerText().catch(() => '');
                            const interesting = /repl|sure|could not|server|saved|save rule|before the bot|refused|did not answer|percent|whole|rule/i;
                            const lines = tree.split('\n').map(line => line.trim()).filter(line => interesting.test(line));
                            const labels = await page.locator('[aria-label]').evaluateAll(nodes => nodes
                                .map(node => (node.getAttribute('aria-label') || '').trim())
                                .filter(label => /repl|sure|could not|server|saved|save rule|before the bot|refused|did not answer|percent|whole|rule/i.test(label)))
                                .catch(() => []);
                            const pending = [...unsettledRequests]
                                .map(request => `${request.method()} ${new URL(request.url()).pathname}`)
                                .filter(item => item.includes('/rules'));
                            throw new Error([
                                `${name}: ${error.message}`,
                                `rules: ${rulesSeen.join(' | ') || 'none'}`,
                                `pending: ${pending.join(' | ') || 'none'}`,
                                `names: ${labels.join(' | ') || 'none'}`,
                                ...lines.slice(0, 30),
                                ...errors,
                            ].join('\n'), { cause: error });
                        }
                    } else {
                        await page.getByText(read, { exact: true }).waitFor({ state: 'visible', timeout: 15000 });
                        if (name !== 'sentence-rule-saved') {
                            await page.getByRole('button', { name: 'Try the rules', exact: true }).dispatchEvent('click');
                            const result = name === 'sentence-rule-passes'
                                ? 'The rule does not apply (95%).'
                                : name === 'sentence-rule-unsure'
                                    ? 'The check was uncertain (61%), so it would ask a person.'
                                    : 'The rule applies (92%).';
                            await page.getByText(result, { exact: true }).waitFor({ state: 'visible', timeout: 15000 });
                        }
                    }
                }
                if (sharedCardScenes.includes(name) && (name !== 'conversation-approval' || sharedCardsOnly)) {
                    try {
                        if (name === 'conversation-approval') {
                            await checkSharedApproval(page, width, theme);
                        } else {
                            await checkSharedCard(page, name, width, theme);
                        }
                    } catch (cause) {
                        const diagnostic = path.join(pictures, `${name}-check-error-${width}-${theme}`);
                        await page.screenshot({ path: `${diagnostic}.png` });
                        await fs.writeFile(`${diagnostic}.txt`, await page.locator('body').ariaSnapshot());
                        throw cause;
                    }
                }
                assert.equal(errors.length, 0, errors.join('\n'));
                await page.screenshot({ path: path.join(pictures, `${name}-${width}-${theme}.png`) });
                if (name === 'bots') {
                    const filter = page.getByRole('textbox', { name: 'Find a bot', exact: true });
                    await fillInto(page, filter, 'missing');
                    await waitForShown(page, 'No matching bots.');
                    await fillInto(page, filter, 'sample-bot');
                    const chat = page.getByRole('button', { name: 'Chat with Sample bot', exact: true });
                    await page.getByRole('link', { name: 'Sample bot', exact: true }).waitFor({ state: 'attached' });
                    if (width === 360) {
                        await clickOnCanvas(page, chat);
                    } else {
                        await chat.press('Enter');
                    }
                    await page.waitForURL(url => url.pathname === `/talk/${botId}`);
                }
                if (name === 'bots-deep') {
                    await waitForShown(page, 'Sample team lead');
                    await waitForShown(page, 'Reports to @sample-bot');
                    const last = sampleBranch.at(-1).name;
                    const label = await showOnCanvas(page, page.getByRole('link', { name: last, exact: true }));
                    const add = await showOnCanvas(page, page.getByRole('button', { name: `New bot under ${last}`, exact: true }));
                    assert(label.width >= 72 && label.x + label.width <= add.x && add.x + add.width <= width,
                        `The deepest bot needs a readable name and a separate action. ${JSON.stringify({ label, add })}`);
                }
                if (name === 'sandbox-paused') {
                    const resume = page.getByRole('button', { name: /^Resume/ });
                    await resume.first().waitFor({ state: 'visible' });
                    assert.equal(await resume.count(), 1, 'The page owns Resume while the screen is embedded.');
                    if (width === 360) {
                        await clickOnCanvas(page, resume);
                    } else {
                        await resume.press('Enter');
                    }
                    await page.getByRole('button', { name: 'Pause', exact: true }).waitFor({ state: 'visible' });
                    assert.equal(sandboxState, 'running');
                }
                if (name === 'conversation-load-failed') {
                    const reread = page.waitForResponse(reply => reply.request().method() === 'GET'
                        && new URL(reply.url()).pathname === `/api/spaces/${spaceId}/threads/${thread.id}/messages/page`
                        && reply.status() === 200);
                    // Enter on a wide window, Space on a phone: both keys take the one action.
                    await page.getByRole('button', { name: 'Try again', exact: true }).press(width === 360 ? 'Space' : 'Enter');
                    await reread;
                    await page.getByText(messages[0].parts[0].text, { exact: true }).first().waitFor({ state: 'attached', timeout: 10000 });
                    assert.equal(conversationLoadRequests, 2, 'the first read failed and the retry read once');
                    const field = page.getByRole('textbox', { name: 'Message to Sample bot', exact: true });
                    await field.press('X');
                    assert.equal(await field.inputValue(), 'X', 'the field takes text once the conversation has been read');
                    await field.fill('');
                    // The description leaves with the failure. Uno debounces accessibility updates, so wait for it.
                    await page.waitForFunction(
                        () => !document.querySelector('[aria-label="Message to Sample bot"]')?.getAttribute('aria-description'),
                        null, { timeout: 5000 });
                    const waitingField = page.getByRole('textbox', {
                        name: 'Message to Sample bot', exact: true,
                        description: /^Available when the conversation has loaded\.$/,
                    });
                    assert.equal(await waitingField.count(), 0, 'the field says nothing about waiting once the conversation is read');
                }
                if (name === 'projects' && width === 360) {
                    await checkPhoneNavLayout(page, width);
                }
                if (name === 'projects') {
                    const filter = page.getByRole('textbox', { name: 'Find a project', exact: true });
                    await fillInto(page, filter, 'missing');
                    await waitForShown(page, 'No matching projects.');
                    await fillInto(page, filter, 'publication');
                    await page.getByRole('link', { name: 'Weekly', exact: true }).waitFor({ state: 'attached' });
                    await checkProjectListKeyboard(page, width, theme);
                }
                if (name === 'project') {
                    const cpu = await context.newCDPSession(page);
                    await cpu.send('Emulation.setCPUThrottlingRate', { rate: 4 });
                    try {
                        await checkProjectDraftsAndKeyboard(page, width, theme);
                    } finally {
                        await cpu.send('Emulation.setCPUThrottlingRate', { rate: 1 });
                        await cpu.detach();
                    }
                    await checkProjectMoveFlow(page, width, theme);
                }
                if (name === 'project-team') {
                    await checkProjectTeam(page, width, theme);
                }
                if (name === 'project-member') {
                    assert.equal(await page.getByRole('button', { name: 'Edit project', exact: true }).count(), 0,
                        'a member is not offered the edit action');
                    assert.equal(await page.getByRole('button', { name: 'More', exact: true }).count(), 0,
                        'a member is not offered the more menu');
                }
                if (name === 'conversation-picker' || name === 'conversation-quick-replies') {
                    await checkCardResponse(page, width, theme, name === 'conversation-picker');
                }
                if (name === 'conversation-reply') {
                    await checkMessageReply(page, width, theme);
                }
                if (name === 'conversation-card-answer-quote') {
                    await checkCardAnswerQuote(page, width);
                }
                if (formScenes.includes(name)) {
                    try {
                        await checkCardFormScene(page, name, width, theme, refusal => { formRefusal = refusal; });
                    } catch (cause) {
                        const diagnostic = path.join(pictures, `${name}-check-error-${width}-${theme}`);
                        await page.screenshot({ path: `${diagnostic}.png` });
                        await fs.writeFile(`${diagnostic}.txt`, await page.locator('body').ariaSnapshot());
                        throw cause;
                    }
                }
                if (Object.hasOwn(displayCalls, name)) {
                    await checkCardDisplay(page, name, width, theme);
                }
                if (name === 'conversation-picker-answered-elsewhere') {
                    const choice = page.getByRole('radio', { name: firstPickerChoice, exact: true });
                    await focusWhenSettled(page, choice, firstPickerChoice);
                    await page.keyboard.press('Enter');
                    const send = page.getByRole('button', { name: 'Send answer', exact: true });
                    await focusWhenSettled(page, send, 'Send answer');
                    const posted = page.waitForRequest(request => request.method() === 'POST'
                        && new URL(request.url()).pathname === `/api/spaces/${spaceId}/threads/${thread.id}/messages`);
                    await page.keyboard.press('Enter');
                    assert.deepEqual((await posted).postDataJSON().answer.choices, [0],
                        'The answer names the first choice.');
                    await waitForShown(page, 'Answered on another device.');
                    await waitForShown(page, `You chose ${pickerCard.choices[1]}.`);
                }
                if (name === 'conversation') {
                    await page.screenshot({ path: path.join(pictures, `finished-run-time-${width}-${theme}.png`) });
                    await checkFinishedRunTime(page);
                    await checkComposerBounds(page, width);
                    await checkPastedAndDroppedFiles(page, uploadedFiles, width, theme);
                    await checkStopBounds(page, width);
                }
                if (name === 'conversation-approval' && !sharedCardsOnly) {
                    await checkApprovalKeepsPosition(page, width, theme);
                }
                if (name === 'conversation') {
                    await checkMediaDialog(page, width, theme);
                    const preview = page.getByRole('button', { name: 'Preview sample-preview.md', exact: true });
                    const closePreview = page.getByRole('button', { name: 'Close preview of sample-preview.md' });
                    const download = page.getByRole('link', { name: 'Download sample-preview.md' });
                    const previewPath = `/files/${sampleFile.id}/native-preview`;
                    const requested = page.waitForRequest(request => request.method() === 'GET'
                        && new URL(request.url()).pathname === `/api/spaces/${spaceId}${previewPath}`);
                    await preview.press('Enter');
                    await requested;
                    await closePreview.waitFor({ state: 'attached' });
                    await page.screenshot({ path: path.join(pictures, `preview-loading-${width}-${theme}.png`) });
                    const loaded = page.waitForResponse(reply => reply.request().method() === 'GET'
                        && new URL(reply.url()).pathname === `/api/spaces/${spaceId}${previewPath}`);
                    completePreview();
                    await loaded;
                    await waitForShown(page, 'Sample preview heading');
                    await waitForPreviewLoaded(page);
                    await page.waitForTimeout(500);
                    assert.equal(externalPreviewRequests, 0);
                    await page.screenshot({ path: path.join(pictures, `preview-markdown-${width}-${theme}.png`) });
                    await closePreview.press('Space');
                    // What each state draws once its answer is applied; the request alone does not prove that.
                    const drawn = {
                        pdf: 'Sample PDF page one summary.',
                        diagram: 'Diagram node Upload file',
                        limit: 'This file exceeds the preview limits. Download the original to keep it.',
                        error: 'Could not show the preview. Download the file to keep it.',
                        malformed: 'This file contains invalid preview data. Download it to keep it.',
                        unsupported: 'This file format has no native preview. Download it to keep it.',
                    };
                    for (const state of ['pdf', 'diagram', 'limit', 'error', 'malformed', 'unsupported']) {
                        const requestPath = `/api/spaces/${spaceId}${previewPath}`;
                        const before = previewRequestCount(requestPath);
                        const settled = state === 'error'
                            ? page.waitForEvent('requestfailed', request => request.method() === 'GET'
                                && new URL(request.url()).pathname === requestPath)
                            : page.waitForResponse(reply => reply.request().method() === 'GET'
                                && new URL(reply.url()).pathname === requestPath);
                        await preview.press('Enter');
                        await closePreview.waitFor({ state: 'attached', timeout: 10000 });
                        await download.waitFor({ state: 'attached' });
                        await settled;
                        await waitForShown(page, drawn[state]);
                        await waitForPreviewLoaded(page);
                        assert.equal(previewRequestCount(requestPath), before + 1,
                            `${state}: expected exactly one preview request`);
                        await page.waitForTimeout(500);
                        assert.equal(previewRequestCount(requestPath), before + 1,
                            `${state}: no second preview request may arrive late`);
                        if (state === 'pdf') {
                            await page.getByRole('button', { name: 'Next PDF page', exact: true }).press('Enter');
                            await page.waitForTimeout(300);
                        }
                        await page.screenshot({ path: path.join(pictures, `preview-${state}-${width}-${theme}.png`) });
                        await closePreview.press('Space');
                        await preview.waitFor({ state: 'attached', timeout: 10000 });
                    }
                    await checkWorkspacePanels(page, width, theme);
                    if (width === 1280) {
                        await checkHtmlPreviewContainment(page, previewFrameRequests, revokedPreviewGrants, () => externalBeaconRequests);
                    }
                    await openBeside(page, 'Files');
                    const panel = page.getByRole('region', { name: 'Files exchanged with Sample bot', exact: true });
                    await checkSingleInlinePicture(panel, panelFile);
                    await checkPictureDialog(page, panel, panelFile, width, theme);
                    const panelPicturePath = `/api/spaces/${spaceId}/files/${panelFile.id}/native-preview`;
                    assert.equal(previewRequestCount(panelPicturePath), 1, 'The Files panel reads its inline picture once.');

                    const panelPreview = panel.getByRole('button', { name: `Preview ${oldPanelFile.name}`, exact: true });
                    const closePanel = panel.getByRole('button', { name: `Close preview of ${oldPanelFile.name}`, exact: true });
                    const requestPath = `/api/spaces/${spaceId}/files/${oldPanelFile.id}/native-preview`;
                    await panelPreview.waitFor({ state: 'attached', timeout: 10000 });
                    for (const state of ['picture', 'picture-error']) {
                        panelPreviewBroken = state === 'picture-error';
                        const before = previewRequestCount(requestPath);
                        const answer = page.waitForResponse(reply => reply.request().method() === 'GET'
                            && new URL(reply.url()).pathname === requestPath);
                        await panelPreview.press('Enter');
                        await closePanel.waitFor({ state: 'attached', timeout: 10000 });
                        await answer;
                        // The preview shows its picture, or its decode failure, only once the answer is drawn.
                        if (state === 'picture') {
                            await panel.getByRole('img', { name: oldPanelFile.name, exact: true })
                                .waitFor({ state: 'attached', timeout: 10000 });
                        } else {
                            await waitForShown(page, 'Could not decode this picture. Download the file to keep it.');
                        }
                        await waitForPreviewLoaded(page);
                        assert.equal(previewRequestCount(requestPath), before + 1,
                            `${state}: expected exactly one panel preview request`);
                        await page.screenshot({ path: path.join(pictures, `preview-${state}-${width}-${theme}.png`) });
                        await closePanel.press('Space');
                        await panelPreview.waitFor({ state: 'attached', timeout: 10000 });
                    }
                    panelPreviewBroken = false;
                }
                if (name === 'bot-editor') {
                    const more = page.getByRole('button', { name: 'More', exact: true });
                    await more.dispatchEvent('click');
                    const selectParent = page.getByRole('menuitem', { name: 'Select parent', exact: true });
                    await selectParent.waitFor({ state: 'attached', timeout: 10000 });
                    await selectParent.dispatchEvent('click');
                    const parentDialog = page.getByRole('heading', { name: 'Select parent', exact: true });
                    await parentDialog.waitFor({ state: 'attached', timeout: 10000 });
                    const close = page.getByRole('button', { name: 'Close', exact: true });
                    assert.equal(await close.count(), 1, 'The parent picker has one Close button.');
                    await close.press('Enter');
                    await parentDialog.waitFor({ state: 'detached', timeout: 10000 });
                    for (const group of ['Personality', 'Model and memory', 'Access and automation', 'Team and limits']) {
                        await page.getByRole('heading', { name: group, exact: true }).waitFor({ state: 'attached' });
                    }
                    await checkBotSectionState(page);
                    await checkPointerPlacesCaret(page, page.getByRole('textbox', { name: 'Name', exact: true }));
                    await checkPointerPlacesCaret(page, page.getByRole('textbox', { name: 'Instructions', exact: true }));
                    await checkPointerPlacesCaretInTallField(page);
                    await checkLeavingWithEdits(page, address);
                }
                if (name === 'bot-editor-limits') {
                    await checkBotRequests(page, width, theme);
                }
                if (name === 'bot-editor-model-picker') {
                    await checkBotEditorModelPicker(page, width, theme, pickerFixture);
                }
                if (name === 'bot-new') {
                    await checkLeavingNewBot(page, titleBefore, () => botCreates);
                }
                if (name === 'usage') {
                    const usageBot = page.getByRole('link', { name: 'Sample bot', exact: true });
                    const bounds = await settledCanvasBounds(page, usageBot);
                    assert(bounds.x >= 0 && bounds.x + bounds.width <= width + 1 && bounds.height >= 32,
                        'The bot link fits the usage row and keeps a full pointer target.');
                    if (width === 360) await clickOnCanvas(page, usageBot);
                    else await usageBot.press('Enter');
                    await page.waitForURL(url => url.searchParams.get('bot') === botId);
                    await page.getByText("Sample bot's most expensive runs in the last 30 days", { exact: true })
                        .waitFor({ state: 'attached' });
                }
                if (name === 'sign-in' || name === 'account') {
                    await checkFieldHints(page, name);
                }
                process.stdout.write(`${name} ${width} ${theme}: passed\n`);
                progress(`${name} ${width} ${theme}`);
                if (name === 'computers-adding') {
                    // Keyboard pass: Tab inside the sheet reaches Copy the command, and Escape closes the sheet.
                    const copy = page.getByRole('button', { name: 'Copy the command', exact: true });
                    await copy.focus();
                    const copyBox = await copy.boundingBox();
                    assert(copyBox && copyBox.x >= 0 && copyBox.x + copyBox.width <= width + 0.5, `Copy button fits at ${width} px`);
                    await page.keyboard.press('Escape');
                    await copy.waitFor({ state: 'detached', timeout: 5000 });
                }
                if (name === 'computers') {
                    // Keyboard pass: Enter on Remove removes the row with no confirmation dialog.
                    const remove = page.getByRole('button', { name: 'Remove Sample laptop', exact: true });
                    await remove.press('Enter');
                    await page.getByRole('heading', { name: 'Sample laptop', exact: true }).waitFor({ state: 'detached', timeout: 5000 });
                    await page.getByRole('heading', { name: 'Sample desktop', exact: true }).waitFor({ state: 'attached' });
                }
                if (heldRoute) {
                    if (name === 'rule-checks-loading') {
                        await heldRoute.fulfill({
                            json: { connection: null, judgedRules: 0, kinds: decisionKinds, judgedRulesAllowed: true },
                        });
                    } else if (name === 'computers-loading') {
                        await heldRoute.fulfill({ json: [] });
                    } else {
                        await heldRoute.fulfill({ status: 503, json: { title: 'Sample server is unavailable.', status: 503 } });
                    }
                    heldRoute = null;
                }
            }
            if (formsOnly || sharedCardsOnly || onlyScenes) {
                await context.close();
                continue;
            }
            current = 'conversation-search';
            await checkConversationSearch(page, width);
            current = 'conversation-unusable-tool-request';
            unusableRegenerateRequests = 0;
            await page.goto(`${origin}/talk/${botId}`);
            const unusableHeading = page.getByRole('heading', {
                name: "Sample bot's model returned a tool request that could not be used.",
                exact: true,
            });
            await unusableHeading.first().waitFor({ state: 'attached', timeout: 60000 });
            assert.equal(await unusableHeading.count(), 1, 'Only the protocol-only reply should show the unusable tool-request state, not the quoted DSML code sample.');
            const handoffCard = page.getByRole('button', { name: 'Sample bot asked Sample helper: List the workspace files.', exact: true });
            await handoffCard.waitFor({ state: 'attached', timeout: 10000 });
            await handoffCard.dispatchEvent('click');
            const handoffHeading = page.getByRole('heading', {
                name: "Sample helper's model returned a tool request that could not be used.",
                exact: true,
            });
            await handoffHeading.first().waitFor({ state: 'attached', timeout: 10000 });
            assert.equal(await handoffHeading.count(), 1, 'A handoff answer cut off inside a tool request shows the plain words, not the raw text.');
            const disclosures = page.getByRole('button', { name: 'Original response', exact: true });
            await disclosures.nth(1).waitFor({ state: 'attached', timeout: 10000 });
            assert.equal(await disclosures.count(), 2, 'The reply and the handoff answer each keep their original behind a disclosure.');
            const originalDisclosure = disclosures.first();
            const handoffDisclosure = disclosures.last();
            await page.screenshot({ path: path.join(pictures, `conversation-unusable-tool-request-${width}-${theme}.png`) });
            assert.equal(await page.getByText('ls -la /handoff-sample', { exact: false }).count(), 0, 'The handoff original stays closed until asked.');
            await focusWhenSettled(page, handoffDisclosure, `The handoff disclosure at ${width}px in ${theme}`);
            await handoffDisclosure.press('Enter');
            const handoffOriginal = page.getByText('ls -la /handoff-sample', { exact: false });
            await handoffOriginal.first().waitFor({ state: 'attached', timeout: 10000 });
            assert.equal(await handoffOriginal.count(), 1, 'The handoff disclosure opens by keyboard.');
            await originalDisclosure.dispatchEvent('click');
            await page.getByRole('button', { name: 'Try again', exact: true }).dispatchEvent('click');
            await page.getByRole('button', { name: 'Stop', exact: true }).waitFor({ state: 'attached', timeout: 10000 });
            assert.equal(unusableRegenerateRequests, 1, 'Try again on an unusable tool-request reply must invoke the existing regenerate flow.');
            progress(`conversation-unusable-tool-request ${width} ${theme}`);
            current = 'conversation-links';
            const destination = `${origin}/sample-external`;
            let sourceNavigations = 0;
            await page.route(destination, route => {
                sourceNavigations++;
                return route.fulfill({
                    contentType: 'text/html', body: '<!DOCTYPE html><title>Sample external destination</title>',
                });
            });

            const loadLinks = async (suffix = '') => {
                await page.goto(`${origin}/talk/${botId}${suffix}`);
                await page.locator('.uno-loader').waitFor({ state: 'hidden', timeout: 60000 });
            };
            const assertSourceOpened = async (previousNavigations) => {
                await page.waitForURL(destination, { timeout: 10000 });
                assert.equal(await page.title(), 'Sample external destination');
                assert.equal(sourceNavigations, previousNavigations + 1, 'One gesture causes one navigation.');
            };
            const openByPointer = async (link, scene) => {
                await link.waitFor({ state: 'visible', timeout: 60000 });
                await page.screenshot({ path: path.join(pictures, `${scene}-${width}-${theme}.png`) });
                const previousNavigations = sourceNavigations;
                await link.click({ timeout: 10000 });
                await assertSourceOpened(previousNavigations);
            };

            const externalSource = page.getByRole('link', { name: /Sample external source,/ });
            await loadLinks();
            await externalSource.waitFor({ state: 'visible', timeout: 60000 });
            assert.equal(await page.getByRole('link', { name: /Sample unsafe source/ }).count(), 0,
                'A source with an unsafe scheme is not a link.');
            assert.equal(page.url(), `${origin}/talk/${botId}`, 'Unsafe schemes do not navigate.');

            // A popup blocker can return a fake successful window instead of null.
            await page.evaluate(() => { window.open = () => ({ closed: false }); });
            await openByPointer(externalSource, 'main-conversation-source');
            progress(`source link by pointer ${width} ${theme}`);

            await loadLinks();
            await externalSource.waitFor({ state: 'visible', timeout: 60000 });
            const beforeKeyboard = sourceNavigations;
            await externalSource.press('Enter');
            await assertSourceOpened(beforeKeyboard);
            progress(`source link by keyboard ${width} ${theme}`);

            await loadLinks(`/side/${sideLinkThread.id}`);
            const sideSource = page.getByRole('link', { name: /Sample side source,/ });
            await openByPointer(sideSource, 'side-chat-source');
            progress(`side chat source link by pointer ${width} ${theme}`);
            current = 'side-chat-actions';
            const tap = async (target, offset) => {
                await target.waitFor({ state: 'visible' });
                let bounds = await target.boundingBox();
                for (let tries = 0; tries < 20; tries++) {
                    await page.waitForTimeout(120);
                    const next = await target.boundingBox();
                    const settled = bounds && next && bounds.x === next.x && bounds.y === next.y;
                    bounds = next;
                    if (settled) {
                        break;
                    }
                }
                assert(bounds, 'The control has pointer bounds.');
                await page.mouse.click(bounds.x + (offset ?? bounds.width / 2), bounds.y + bounds.height / 2);
            };
            const botSettings = page.getByRole('button', { name: 'Open Sample bot settings', exact: true });
            await loadLinks();
            await tap(botSettings, 24);
            await page.waitForURL(`${origin}/bots/${botId}`);
            await page.getByRole('textbox', { name: 'Instructions', exact: true }).waitFor({ state: 'attached' });
            await loadLinks();
            await tap(botSettings, 68);
            await page.waitForURL(`${origin}/bots/${botId}`);
            await loadLinks('/side');
            const captureSideChats = name => page.screenshot({ path: path.join(pictures, `${name}-${width}-${theme}.png`) });
            await page.getByRole('button', { name: 'Loading side chats', exact: true }).waitFor({ state: 'visible' });
            await captureSideChats('side-chats-loading');
            finishSideChatRead();
            const trySideChats = page.getByRole('button', { name: 'Try again', exact: true });
            await trySideChats.waitFor({ state: 'visible' });
            await captureSideChats('side-chats-error');
            await tap(trySideChats);
            const deleteRow = page.getByRole('button', { name: 'Delete Sample side chat', exact: true });
            await tap(deleteRow);
            const keepSideChat = page.getByRole('button', { name: 'Keep it', exact: true });
            await keepSideChat.waitFor({ state: 'visible' });
            await focusSettled(page);
            // Use Uno's accessibility activation for popups, as in the main conversation menu checks.
            await keepSideChat.dispatchEvent('click');
            await keepSideChat.waitFor({ state: 'hidden' });
            assert.equal(sideChatDeleted, false, 'Keeping the chat preserves it.');
            await page.getByRole('link', { name: /Sample side chat/ }).click();
            await page.waitForURL(`${origin}/talk/${botId}/side/${sideLinkThread.id}`);
            const sideChat = page.getByRole('region', { name: 'Side chats with Sample bot', exact: true });
            await sideChat.getByRole('textbox', { name: 'Message to Sample bot', exact: true }).waitFor({ state: 'visible' });
            await focusSettled(page);
            try {
                await page.getByRole('button', { name: 'More side chat actions', exact: true }).dispatchEvent('click');
                await page.getByRole('menuitem', { name: 'Save conversation as Markdown', exact: true }).waitFor({ state: 'visible' });
                const deleteMenuItem = page.getByRole('menuitem', { name: 'Delete side chat', exact: true });
                await deleteMenuItem.waitFor({ state: 'visible' });
                await deleteMenuItem.dispatchEvent('click');
                await keepSideChat.waitFor({ state: 'visible' });
            } catch (error) {
                await captureSideChats('side-chat-actions-failure');
                throw error;
            }
            const deleteSideChat = page.getByRole('button', { name: 'Delete side chat', exact: true });
            await deleteSideChat.waitFor({ state: 'visible' });
            await captureSideChats('side-chat-delete');
            await deleteSideChat.dispatchEvent('click');
            await page.waitForURL(`${origin}/talk/${botId}/side`);
            assert.equal(sideChatDeleted, true, 'Confirming the deletion removes the side chat.');
            await deleteRow.waitFor({ state: 'hidden' });
            const deletedNotice = page.getByLabel('Success Deleted Sample side chat.', { exact: true });
            await deletedNotice.waitFor({ state: 'visible' });
            await captureSideChats('side-chats-empty');
            progress(`side chat actions ${width} ${theme}`);

            current = 'side-chat-pages';
            await loadLinks('/side');
            const olderChats = page.getByRole('button', { name: 'Older side chats', exact: true });
            await olderChats.waitFor({ state: 'visible' });
            await captureSideChats('side-chats-compact');
            await tap(olderChats);
            await page.getByRole('button', { name: 'Loading older side chats', exact: true }).waitFor({ state: 'visible' });
            finishOlderSideChatRead();
            await page.getByRole('link', { name: /Sample older side chat/ }).waitFor({ state: 'visible' });
            progress(`side chat pages ${width} ${theme}`);

            current = 'memory-action-toast';
            await loadLinks('/memory');
            const removeNote = page.getByRole('button', { name: `Remove the note: ${sampleNote.text}`, exact: true });
            await removeNote.waitFor({ state: 'visible' });
            const memoryHeading = page.getByRole('heading', { name: 'Memory', exact: true });
            const { y: initialHeadingY } = await boxOf(page, memoryHeading);
            await removeNote.dispatchEvent('click');
            const undoNote = page.getByRole('button', { name: `Undo removing the note: ${sampleNote.text}`, exact: true });
            // The action enters the browser tree before the new row pushes the screen down.
            const memoryBounds = await boxOf(page, memoryHeading, box => box.y > initialHeadingY);
            const undoBounds = await boxOf(page, undoNote);
            assert.ok(undoBounds.y + undoBounds.height <= memoryBounds.y,
                `Undo has its own space above the screen at ${width}px in ${theme}. Undo ${JSON.stringify(undoBounds)}, heading ${JSON.stringify(memoryBounds)}.`);
            await captureSideChats('toast-undo');
            await undoNote.dispatchEvent('click');
            await removeNote.waitFor({ state: 'visible' });
            await undoNote.waitFor({ state: 'detached' });
            progress(`toast action ${width} ${theme}`);

            progress(`closing the ${width} ${theme} context`);
            await context.close();
        }
    }
    assert.equal(errors.length, 0, errors.join('\n'));
} finally {
    progress('closing the browser');
    await browser.close();
    await new Promise(resolve => server.close(resolve));
    clearTimeout(stallTimer);
}

// Browser Back and closing the tab both ask before unsaved edits are dropped, and neither asks once there are none.
// A PNG of flat squares, two across, one for each colour: the sample animation sheet.
function flatSheetPng(colours, cell) {
    const across = 2;
    const [width, height] = [across * cell, Math.ceil(colours.length / across) * cell];
    const rows = Buffer.alloc(height * (1 + (width * 4)));
    for (let y = 0; y < height; y++) {
        for (let x = 0; x < width; x++) {
            const colour = colours[(Math.floor(y / cell) * across) + Math.floor(x / cell)];
            rows.set([...colour, 255], (y * (1 + (width * 4))) + 1 + (x * 4));
        }
    }
    const crcTable = Array.from({ length: 256 }, (_, n) => {
        let c = n;
        for (let k = 0; k < 8; k++) { c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; }
        return c >>> 0;
    });
    const chunk = (type, data) => {
        const body = Buffer.concat([Buffer.from(type, 'ascii'), data]);
        let crc = 0xffffffff;
        for (const byte of body) { crc = crcTable[(crc ^ byte) & 0xff] ^ (crc >>> 8); }
        const [length, check] = [Buffer.alloc(4), Buffer.alloc(4)];
        length.writeUInt32BE(data.length);
        check.writeUInt32BE((crc ^ 0xffffffff) >>> 0);
        return Buffer.concat([length, body, check]);
    };
    const header = Buffer.alloc(13);
    header.writeUInt32BE(width, 0);
    header.writeUInt32BE(height, 4);
    header.set([8, 6, 0, 0, 0], 8);
    return Buffer.concat([
        Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
        chunk('IHDR', header), chunk('IDAT', zlib.deflateSync(rows)), chunk('IEND', Buffer.alloc(0)),
    ]);
}

// The heads of the Look card's preview as the canvas draws them, in reading order: each is a disc of one of the sample
// sheet's flat colours, and nothing else on the screen is. The boxes of the tree beside the canvas are not used, because
// a box whose ancestor moved can be stale.
async function lookHeads(page) {
    const shot = (await page.screenshot()).toString('base64');
    const reader = await page.context().newPage();
    try {
        await reader.setContent('<canvas id="c"></canvas>');
        return await reader.evaluate(async ([base64, colours]) => {
            const image = new Image();
            await new Promise((resolve, reject) => {
                image.onload = resolve;
                image.onerror = () => reject(new Error('A screenshot could not be decoded.'));
                image.src = `data:image/png;base64,${base64}`;
            });
            const canvas = document.getElementById('c');
            [canvas.width, canvas.height] = [image.width, image.height];
            const context = canvas.getContext('2d');
            context.drawImage(image, 0, 0);
            const pixels = context.getImageData(0, 0, image.width, image.height).data;
            // Every eighth pixel is enough to find a disc 96 across. Points of one colour that touch are one head.
            const step = 8;
            const [across, down] = [Math.floor(image.width / step), Math.floor(image.height / step)];
            const poseAt = (column, row) => {
                const at = (((row * step) * image.width) + (column * step)) * 4;
                return colours.findIndex(colour => colour.every((channel, index) => Math.abs(pixels[at + index] - channel) <= 12));
            };
            const seen = new Uint8Array(across * down);
            const heads = [];
            for (let row = 0; row < down; row++) {
                for (let column = 0; column < across; column++) {
                    const pose = poseAt(column, row);
                    if (pose < 0 || seen[(row * across) + column]) { continue; }
                    const open = [[column, row]];
                    seen[(row * across) + column] = 1;
                    let [sumX, sumY, count] = [0, 0, 0];
                    while (open.length > 0) {
                        const [x, y] = open.pop();
                        sumX += x; sumY += y; count++;
                        for (const [nextX, nextY] of [[x - 1, y], [x + 1, y], [x, y - 1], [x, y + 1]]) {
                            if (nextX >= 0 && nextY >= 0 && nextX < across && nextY < down
                                && !seen[(nextY * across) + nextX] && poseAt(nextX, nextY) === pose) {
                                seen[(nextY * across) + nextX] = 1;
                                open.push([nextX, nextY]);
                            }
                        }
                    }
                    if (count >= 40) {
                        heads.push({ pose, x: Math.round(sumX / count * step), y: Math.round(sumY / count * step) });
                    }
                }
            }
            // Heads in one row of the card stand within half a head of each other.
            return heads.sort((one, other) => Math.abs(one.y - other.y) > 48 ? one.y - other.y : one.x - other.x);
        }, [shot, sheetColours]);
    } finally {
        await reader.close();
    }
}

// The colour of one pixel of the canvas.
async function colourAt(page, x, y) {
    const dot = await page.screenshot({ clip: { x, y, width: 1, height: 1 } });
    // One pixel of an 8 bit PNG: its data is a filter byte and then the pixel, and with no pixel beside it every
    // filter leaves the pixel as it is.
    let [at, data] = [8, []];
    while (at < dot.length) {
        const length = dot.readUInt32BE(at);
        if (dot.toString('ascii', at + 4, at + 8) === 'IDAT') { data.push(dot.subarray(at + 8, at + 8 + length)); }
        at += 12 + length;
    }
    return [...zlib.inflateSync(Buffer.concat(data)).subarray(1, 4)];
}

function nearColour(one, other) {
    return one.every((channel, index) => Math.abs(channel - other[index]) <= 12);
}

// The accessible box of each composer button must stand where the button is drawn. The semantic tree and the canvas are
// separate, so the check asks the canvas where the button is drawn: focusing a button draws its focus ring, and the
// pixels that change between another, far away control being focused and the button being focused are the ring, found
// in a picture much larger than the box so that it is seen whole whatever the box says. Every edge of the ring must sit
// where the same edge of the box does, within 2 px (the ring of a button with an icon stands 4 px outside it). The runtime
// moves a box only when the control's own offset or size changes, so a box whose ancestor moved is stale. Opening and
// closing the options row, growing the field, and a run starting are the moves that find it.
async function composerRingCheck(page) {
    const field = page.getByRole('textbox', { name: 'Message to Sample bot', exact: true });
    // The ring of an icon button stands this far outside its box.
    const composerRingOutset = { 'More options': 4 };
    const margin = 48;
    const reader = await page.context().newPage();
    await reader.setContent('<canvas id="c"></canvas>');
    // Three pictures of the same place: with the field focused, with the button focused, and with a control far away
    // focused. Focus inside the composer draws things that are not the ring (the frame's edge, the field's underline), and
    // they are exactly what differs between the first and the third. The pixels that differ between the first and the
    // second, and are not among those, are the ring, whatever color it is on whatever the button is filled with. The
    // box around them is where the button's ring is drawn.
    const ringBetween = async (inField, onButton, elsewhere) => reader.evaluate(async ([one, two, three]) => {
        const load = async base64 => {
            const image = new Image();
            await new Promise((resolve, reject) => {
                const deadline = setTimeout(() => reject(new Error('A screenshot did not decode within 10 s.')), 10000);
                image.onload = () => { clearTimeout(deadline); resolve(); };
                image.onerror = () => { clearTimeout(deadline); reject(new Error('A screenshot could not be decoded.')); };
                image.src = `data:image/png;base64,${base64}`;
            });
            const canvas = document.getElementById('c');
            canvas.width = image.width;
            canvas.height = image.height;
            const context = canvas.getContext('2d');
            context.drawImage(image, 0, 0);
            return context.getImageData(0, 0, image.width, image.height);
        };
        const differs = (p, q, i) => Math.abs(p.data[i] - q.data[i]) + Math.abs(p.data[i + 1] - q.data[i + 1]) + Math.abs(p.data[i + 2] - q.data[i + 2]) > 60;
        const [a, b, c] = [await load(one), await load(two), await load(three)];
        let [left, top, right, bottom, count] = [Infinity, Infinity, -1, -1, 0];
        for (let y = 0; y < a.height; y++) {
            for (let x = 0; x < a.width; x++) {
                const i = (y * a.width + x) * 4;
                if (differs(a, b, i) && !differs(a, c, i)) {
                    left = Math.min(left, x);
                    top = Math.min(top, y);
                    right = Math.max(right, x);
                    bottom = Math.max(bottom, y);
                    count++;
                }
            }
        }
        return { left, top, right, bottom, count };
    }, [inField.toString('base64'), onButton.toString('base64'), elsewhere.toString('base64')]);
    // A control far from the picture, to leave the focus on for the third picture.
    const farAway = async clip => {
        const controls = page.locator('button, a[href]');
        const total = await controls.count();
        for (let index = 0; index < total; index++) {
            const box = await controls.nth(index).boundingBox({ timeout: 500 }).catch(() => null);
            if (box && (box.x + box.width < clip.x - 24 || box.x > clip.x + clip.width + 24
                || box.y + box.height < clip.y - 24 || box.y > clip.y + clip.height + 24)) {
                return controls.nth(index);
            }
        }
        throw new Error('The page has no control far from the composer to leave the focus on.');
    };
    const misses = async label => {
        const button = page.getByRole('button', { name: label, exact: true });
        const box = await button.count() === 1 ? await button.boundingBox({ timeout: 1000 }) : null;
        if (!box) {
            return [`${label} has no accessible box`];
        }
        const viewport = page.viewportSize();
        const x0 = Math.max(0, Math.floor(box.x) - margin);
        const y0 = Math.max(0, Math.floor(box.y) - margin);
        const clip = {
            x: x0,
            y: y0,
            width: Math.min(viewport.width, Math.ceil(box.x + box.width) + margin) - x0,
            height: Math.min(viewport.height, Math.ceil(box.y + box.height) + margin) - y0,
        };
        await page.mouse.move(1, 1);
        await field.focus();
        await page.waitForTimeout(200);
        const inField = await page.screenshot({ clip });
        await button.focus();
        await page.waitForTimeout(200);
        const onButton = await page.screenshot({ clip });
        await (await farAway(clip)).focus();
        await page.waitForTimeout(200);
        const elsewhere = await page.screenshot({ clip });
        const { left, top, right, bottom, count } = await withDeadline(ringBetween(inField, onButton, elsewhere), 20000,
            'the focus ring pictures to be compared');
        const outset = composerRingOutset[label] ?? 0;
        const expected = {
            left: Math.floor(box.x) - outset,
            top: Math.floor(box.y) - outset,
            right: Math.ceil(box.x + box.width) - 1 + outset,
            bottom: Math.ceil(box.y + box.height) - 1 + outset,
        };
        const drawn = { left: clip.x + left, top: clip.y + top, right: clip.x + right, bottom: clip.y + bottom };
        const off = ['left', 'top', 'right', 'bottom'].filter(edge => count === 0 || Math.abs(drawn[edge] - expected[edge]) > 2);
        return off.length === 0 ? [] : [
            `${label}: ${count === 0 ? 'no focus ring is drawn' : `its focus ring is drawn from ${drawn.left},${drawn.top} to ${drawn.right},${drawn.bottom}`}, `
            + `but its accessible box says ${expected.left},${expected.top} to ${expected.right},${expected.bottom} (box ${JSON.stringify(box)}); off at: ${off.join(', ')}`,
        ];
    };
    const settled = async (state, names) => {
        let found = [];
        const until = Date.now() + 3000;
        do {
            await page.waitForTimeout(250);
            found = [];
            for (const label of names) {
                found.push(...await misses(label));
            }
        } while (found.length > 0 && Date.now() < until);
        assert.equal(found.length, 0, `${state}: the accessible boxes are not where the buttons are drawn.\n${found.join('\n')}`);
    };
    return { settled, close: () => reader.close() };
}

// A finished run takes no row above the composer. Its time is in the bar under it, said in words to a screen reader.
async function checkFinishedRunTime(page) {
    const took = page.locator('[xamlautomationid="ConversationRunTime"]');
    await took.and(page.locator('[aria-label="completed, took 9 seconds"]')).waitFor({ state: 'attached', timeout: 10000 });
    const box = await took.boundingBox();
    assert.ok(box && box.width > 0 && box.height > 0, 'The run time is drawn in the bar.');
    assert.equal(await page.locator('[xamlautomationid="LiveStrip"]').isVisible(), false,
        'A finished run leaves no strip above the composer.');
}

async function checkComposerBounds(page, width) {
    const field = page.getByRole('textbox', { name: 'Message to Sample bot', exact: true });
    const buttons = ['More options', 'Send'];
    const { settled, close } = await composerRingCheck(page);
    const more = page.getByRole('button', { name: 'More options', exact: true });
    const attach = page.getByRole('menuitem', { name: 'Attach file', exact: true });

    try {
        await settled('empty field', ['More options']);
        await field.focus();
        await page.keyboard.type('one');
        await page.keyboard.press('Shift+Enter');
        await page.keyboard.type('two');
        await page.keyboard.press('Shift+Enter');
        await page.keyboard.type('three');
        await settled('field three lines tall', buttons);

        const before = await field.boundingBox();
        const [moreBounds, sendBounds] = await Promise.all([
            more.boundingBox(), page.getByRole('button', { name: 'Send', exact: true }).boundingBox(),
        ]);
        assert.ok(before && moreBounds && sendBounds, 'The draft and actions are drawn.');
        assert.ok(before.x <= moreBounds.x + 1 && before.x + before.width >= sendBounds.x + sendBounds.width - 1,
            'The multiline draft spans the full toolbar.');
        assert.ok(Math.abs(moreBounds.y + moreBounds.height - sendBounds.y - sendBounds.height) < 2
            && Math.min(moreBounds.y, sendBounds.y) >= before.y + before.height - 1,
            'Both actions stand below the draft on the same baseline.');
        await more.press('Enter');
        await attach.waitFor({ state: 'visible', timeout: 5000 });
        assert.deepEqual(await field.boundingBox(), before, 'Opening the plus menu keeps the multiline field in place.');
        await page.keyboard.press('Escape');
        await attach.waitFor({ state: 'hidden', timeout: 5000 });
        await settled('multiline field after dismissing the menu', buttons);
        await checkShortComposer(page, field);
        await field.focus();
        await page.keyboard.press('ControlOrMeta+A');
        await page.keyboard.press('Delete');
        await page.waitForTimeout(250);
    } finally {
        await close();
    }
}

// Opening a keyboard or shrinking a split window leaves less room for the draft. Long text scrolls
// inside its field, leaving room for the conversation and an unobstructed Send button.
async function checkShortComposer(page, field) {
    const viewport = page.viewportSize();
    const height = 320;
    const draft = Array.from({ length: 12 }, (_, i) => `Sample line ${i + 1}`).join('\n');
    try {
        await fillInto(page, field, draft);
        const tall = await boxOf(page, field, box => box.height > height / 3);
        await page.setViewportSize({ width: viewport.width, height });
        const short = await boxOf(page, field, box => box.height > 0 && box.height < tall.height);
        const send = await boxOf(page, page.getByRole('button', { name: 'Send', exact: true }),
            box => box.y + box.height <= height && box.y >= short.y);
        assert(send.y >= short.y + short.height - 1 && send.x + send.width <= viewport.width,
            'Send stays below the draft in a short window.');
        assert.equal(await field.inputValue(), draft, 'Resizing keeps the whole draft.');
    } finally {
        await page.setViewportSize(viewport);
    }
}

// A picture on the clipboard arrives with the page's paste event, and files dropped anywhere on the conversation
// attach to it. Each step waits for what the page did, never for a set time: a paste reports whether the page took
// it from the field, an upload is waited for by count, and the drop line is waited for as it comes and goes.
async function checkPastedAndDroppedFiles(page, uploadedFiles, width, theme) {
    const field = page.getByRole('textbox', { name: 'Message to Sample bot', exact: true });
    const dropLine = page.getByText('Drop the files to attach them.', { exact: true });
    const pasteFailed = page.getByLabel('Error What was pasted could not be attached.', { exact: true });
    // A complete PNG (signature, header, pixels, end), so what is uploaded can be checked byte for byte.
    const png = [...Buffer.from(samplePng, 'base64')];
    // A file copied from storage carries the time it was last changed; a picture the browser made for the paste, now.
    const longAgo = Date.parse('2024-03-01T09:00:00Z');
    // Dispatches a paste on the element with the focus, as Ctrl+V does. True when the page's paste script took it from
    // the field. The field also handles a paste, so this is read on the body, after the script's listener on the
    // document and before any listener of the field.
    const paste = (files, text) => page.evaluate(({ files, text }) => {
        const clipboardData = new DataTransfer();
        for (const file of files) {
            clipboardData.items.add(new File([new Uint8Array(file.bytes)], file.name, {
                type: 'image/png',
                lastModified: file.lastModified ?? Date.now(),
            }));
        }
        if (text) {
            clipboardData.setData('text/plain', text);
        }
        const event = new ClipboardEvent('paste', { clipboardData, bubbles: true, cancelable: true });
        let taken = false;
        const look = seen => { taken = seen.defaultPrevented; };
        document.body.addEventListener('paste', look, { capture: true, once: true });
        document.activeElement.dispatchEvent(event);
        document.body.removeEventListener('paste', look, { capture: true });
        return taken;
    }, { files, text });
    const uploadsAre = async (count, message) => {
        const deadline = Date.now() + 10000;
        while (uploadedFiles.length < count && Date.now() < deadline) {
            await new Promise(resolve => setTimeout(resolve, 50));
        }
        assert.equal(uploadedFiles.length, count, message);
    };
    const held = () => page.evaluate(() => globalThis.droverPaste.held());
    // The platform reads a drag from the document's drag events by where the pointer is, so the events carry the point.
    const holdOver = (files, text) => page.evaluate(({ files, text }) => {
        // A drop made by script has no file-system handle behind its item; the platform then reads the file itself.
        Object.defineProperty(
            DataTransferItem.prototype, 'getAsFileSystemHandle', { value: undefined, configurable: true });
        const dataTransfer = new DataTransfer();
        for (const file of files) {
            dataTransfer.items.add(new File([new Uint8Array(file.bytes)], file.name, { type: 'image/png' }));
        }
        if (text) {
            dataTransfer.setData('text/plain', text);
        }
        const point = { clientX: Math.round(innerWidth * 0.6), clientY: Math.round(innerHeight * 0.25) };
        const target = document.elementFromPoint(point.clientX, point.clientY) ?? document.body;
        globalThis.droverCheckDrag = { dataTransfer, point, target };
    }, { files, text });
    // The platform ignores a dragleave while the pointer is still over the window, so leaving carries a point at its
    // edge, as a person's drag out of the window does.
    const dragEvent = type => page.evaluate(type => {
        const { dataTransfer, point, target } = globalThis.droverCheckDrag;
        const at = type === 'dragleave' ? { clientX: 0, clientY: 0 } : point;
        const destination = target.isConnected ? target : document.body;
        destination.dispatchEvent(new DragEvent(type, { dataTransfer, bubbles: true, cancelable: true, ...at }));
    }, type);
    // A person's drag sends dragover again and again while it is held; so does this, until the drop line is shown.
    const dragUntilShown = async message => {
        const deadline = Date.now() + 10000;
        await dragEvent('dragenter');
        while (await dropLine.count() === 0) {
            assert.ok(Date.now() < deadline, message);
            await dragEvent('dragover');
        }
    };
    const waitDropLineGone = async message => {
        try {
            await dropLine.waitFor({ state: 'detached', timeout: 5000 });
        } catch (cause) {
            throw new Error(`${message} (still shown: ${await dropLine.count()}).`, { cause });
        }
    };

    // Text and a picture together: the text is what was meant, so the page leaves the paste to the field.
    await field.focus();
    assert.equal(await paste([{ name: 'mixed.png', bytes: png, lastModified: longAgo }], 'some words'), false,
        'A picture pasted with text beside it is left to the text field.');

    // A screenshot alone: the browser names it image.png at the moment of the paste, and it is named for that moment.
    assert.equal(await paste([{ name: 'image.png', bytes: png }]), true,
        'A picture pasted alone is taken by the page.');
    await uploadsAre(1, 'A picture pasted with no text uploads once, and the mixed paste before it uploaded nothing.');
    assert.match(uploadedFiles[0].name, /^Pasted image \d{4}-\d{2}-\d{2} \d{2}\.\d{2}\.png$/);
    assert.deepEqual([...uploadedFiles[0].bytes], png, 'The picture is uploaded byte for byte.');
    await page.getByRole('button', { name: `Remove ${uploadedFiles[0].name}`, exact: true })
        .waitFor({ state: 'attached', timeout: 10000 });
    await page.screenshot({ path: path.join(pictures, `pasted-picture-${width}-${theme}.png`) });

    // A file copied from storage keeps its own name, even image.png.
    assert.equal(await paste([{ name: 'image.png', bytes: png, lastModified: longAgo }]), true);
    await uploadsAre(2, 'A file copied from storage and pasted uploads once.');
    assert.equal(uploadedFiles[1].name, 'image.png', 'A copied file named image.png keeps its name.');

    // A file that cannot be read fails the whole paste once, and every byte held for it is let go.
    await page.evaluate(() => {
        const reading = Blob.prototype.arrayBuffer;
        let calls = 0;
        Blob.prototype.arrayBuffer = function () {
            calls++;
            return calls === 2 ? Promise.reject(new Error('Sample read failure')) : reading.call(this);
        };
        globalThis.droverCheckRead = () => { Blob.prototype.arrayBuffer = reading; };
    });
    await field.focus();
    assert.equal(await paste([
        { name: 'first.png', bytes: png, lastModified: longAgo },
        { name: 'second.png', bytes: png, lastModified: longAgo },
    ]), true);
    await pasteFailed.waitFor({ state: 'visible', timeout: 10000 });
    await page.evaluate(() => globalThis.droverCheckRead());
    assert.equal(await held(), 0, 'A paste that failed holds no bytes.');
    const [toastBounds, fieldBounds] = await Promise.all([pasteFailed.boundingBox(), field.boundingBox()]);
    assert.ok(toastBounds && fieldBounds && toastBounds.y < 100 && toastBounds.y + toastBounds.height < fieldBounds.y,
        'The error appears at the top, clear of the composer.');
    assert.equal(await field.evaluate(node => document.activeElement === node), true, 'The error leaves focus in the composer.');
    const draft = await field.inputValue();
    await page.keyboard.press('End');
    await page.keyboard.type('abc');
    assert.equal(await field.inputValue(), draft + 'abc', 'Typing continues without refocusing after a failed paste.');
    await page.keyboard.press('Backspace');
    await page.keyboard.press('Backspace');
    await page.keyboard.press('Backspace');
    assert.equal(await page.getByRole('button', { name: /^Dismiss:/ }).count(), 0, 'Routine errors need no dismissal.');
    await page.screenshot({ path: path.join(pictures, `toast-error-${width}-${theme}.png`) });
    if (width === 360) {
        const x = toastBounds.x + toastBounds.width / 4;
        const y = toastBounds.y + toastBounds.height / 2;
        await page.mouse.move(x, y);
        await page.mouse.down();
        await page.mouse.move(x + 112, y, { steps: 8 });
        await page.mouse.up();
        await pasteFailed.waitFor({ state: 'detached', timeout: 1500 });
    }
    await pasteFailed.waitFor({ state: 'detached', timeout: 8000 });
    assert.equal(uploadedFiles.length, 2, 'Nothing of a paste that failed is uploaded.');

    // The drop line goes away after a drop and after a drag leaves the conversation.
    // Files held over the message list: the drop line shows, and goes when the files leave the conversation.
    await holdOver([{ name: 'left.png', bytes: png }]);
    await dragUntilShown('Files held over the message list show the drop line.');
    await page.screenshot({ path: path.join(pictures, `drop-cue-${width}-${theme}.png`) });
    await dragEvent('dragleave');
    await waitDropLineGone('A drag leaving the conversation left the drop line on screen');

    // Words dragged over the conversation are refused at release: nothing is uploaded and no line is left behind.
    await holdOver([], 'Sample dragged words');
    await dragEvent('dragenter');
    await dragEvent('dragover');
    await dragEvent('drop');
    assert.equal(await dropLine.count(), 0, 'Words held over the conversation never show the drop line.');

    // Files dropped on the message list attach to the conversation, and the line goes with the drop.
    await holdOver([{ name: 'dropped.png', bytes: png }]);
    await dragUntilShown('Files held over the message list after a refused drag show the drop line.');
    await dragEvent('drop');
    await waitDropLineGone('A file dropped on the conversation left the drop line on screen');
    await uploadsAre(3, 'A file dropped on the message list uploads to the conversation; the dragged words did not.');
    assert.equal(uploadedFiles[2].name, 'dropped.png');
    assert.deepEqual([...uploadedFiles[2].bytes], png);

    // A drag cancelled without a delivered dragleave or drop (such as Escape inside the viewport): normal pointer
    // input clears the drop line and restores hit-testing on both the message list and the composer.
    await holdOver([{ name: 'cancelled.png', bytes: png }]);
    await dragUntilShown('Files held over the message list before a cancelled drag show the drop line.');
    await page.evaluate(() => {
        const { dataTransfer, point, target } = globalThis.droverCheckDrag;
        const destination = target.isConnected ? target : document.body;
        destination.dispatchEvent(new DragEvent('dragleave', { dataTransfer, bubbles: true, cancelable: true, ...point }));
    });
    const dragPoint = await page.evaluate(() => globalThis.droverCheckDrag.point);
    await page.mouse.move(dragPoint.clientX, dragPoint.clientY);
    await page.mouse.move(dragPoint.clientX + 8, dragPoint.clientY + 8);
    await waitDropLineGone('A cancelled drag left the drop line on screen');
    assert.equal(uploadedFiles.length, 3, 'A cancelled drag uploads nothing.');
    await page.evaluate(() => new Promise(resolve =>
        requestAnimationFrame(() => requestAnimationFrame(resolve))));

    // One real mouse click opening the preview is the smallest proof that message list hit-testing came back.
    const preview = page.getByRole('button', { name: `Preview ${oldPanelFile.name}`, exact: true });
    const closePreview = page.getByRole('button', { name: `Close preview of ${oldPanelFile.name}`, exact: true });
    // Attachments and the phone toolbar can leave this older message behind the composer.
    const messageBottom = await preview.evaluate(button =>
        button.closest('.uno-semantic-scroll-port')?.getBoundingClientRect().bottom);
    assert.ok(messageBottom, 'The preview belongs to a scrollable message list.');
    const previewBox = await showOnCanvas(page, preview, page.viewportSize().height - messageBottom + 24);
    assert.ok(previewBox.y + previewBox.height <= messageBottom, 'The preview is above the composer.');
    await page.mouse.click(previewBox.x + previewBox.width / 2, previewBox.y + previewBox.height / 2);
    await closePreview.waitFor({ state: 'attached', timeout: 5000 }).catch(cause => {
        throw new Error('The message list did not open a file preview by mouse click after a cancelled drag.', { cause });
    });
    // Close by keyboard, as the other preview checks do, so a canvas click on the expanded card is not needed.
    await closePreview.press('Space');
    await closePreview.waitFor({ state: 'detached', timeout: 5000 });
    await preview.waitFor({ state: 'attached', timeout: 5000 });

    const more = page.getByRole('button', { name: 'More options', exact: true });
    const moreBox = await more.boundingBox({ timeout: 5000 });
    assert.ok(moreBox, 'More options has an accessible box in the composer.');
    await page.mouse.click(moreBox.x + moreBox.width / 2, moreBox.y + moreBox.height / 2);
    const attach = page.getByRole('menuitem', { name: 'Attach file', exact: true });
    await attach.waitFor({ state: 'attached', timeout: 5000 });
    await page.keyboard.press('Escape');
    await attach.waitFor({ state: 'hidden', timeout: 5000 });

    const fieldBox = await field.boundingBox({ timeout: 5000 });
    assert.ok(fieldBox, 'The message field has an accessible box in the composer.');
    const fieldBefore = await field.inputValue();
    await page.mouse.click(fieldBox.x + fieldBox.width / 2, fieldBox.y + fieldBox.height / 2);
    // The click puts focus on the field a frame or more later. A person cannot type before that, so the check waits
    // until focus has stayed on the field for 300 ms. Letters typed sooner land elsewhere and are lost.
    await page.waitForFunction(() => {
        const now = performance.now();
        if (document.activeElement?.getAttribute('aria-label') !== 'Message to Sample bot') {
            window.droverFieldFocusSince = undefined;
            return false;
        }

        window.droverFieldFocusSince ??= now;
        return now - window.droverFieldFocusSince >= 300;
    }, null, { polling: 50, timeout: 5000 }).catch(async cause => {
        const focused = await page.evaluate(() =>
            document.activeElement?.getAttribute('aria-label') || document.activeElement?.tagName);
        throw new Error(`A mouse click on the composer field did not keep focus on it after a cancelled drag (focus: ${JSON.stringify(focused)}).`, { cause });
    });
    await page.keyboard.type('after cancel');
    await page.waitForFunction(
        before => {
            const value = document.querySelector('[aria-label="Message to Sample bot"]')?.value ?? '';
            return value.includes('after cancel') && value.length === before.length + 'after cancel'.length;
        },
        fieldBefore,
        { timeout: 5000 }).catch(async cause => {
        throw new Error(`The composer field did not accept typed text after a cancelled drag (value: ${JSON.stringify(await field.inputValue())}).`, { cause });
    });
    await page.keyboard.press('ControlOrMeta+A');
    await page.keyboard.press('Delete');
    await page.waitForFunction(
        () => document.querySelector('[aria-label="Message to Sample bot"]')?.value === '',
        null,
        { timeout: 5000 });

    // More than a hundred files in one paste are one paste: the first hundred are taken and the person is told.
    await field.focus();
    assert.equal(await paste(Array.from({ length: 150 }, (_, index) => ({
        name: `many ${index + 1}.png`, bytes: png, lastModified: longAgo,
    }))), true);
    const uploadWarning = page.getByLabel('Warning Only the first 100 files were taken.', { exact: true });
    await uploadWarning.waitFor({ state: 'attached', timeout: 10000 });
    const remove = page.getByRole('button', { name: /^Remove / });
    await remove.nth(102).waitFor({ state: 'attached', timeout: 10000 });
    assert.equal(await remove.count(), 103, 'The hundred files taken stand beside the three attached before.');
    assert.equal(await held(), 0, 'Bytes the conversation did not collect are let go once the paste is reported.');
    while (await remove.count() > 0) {
        await remove.first().dispatchEvent('click');
    }
    await uploadWarning.waitFor({ state: 'detached', timeout: 8000 });

    // The paste belongs to the field it was made in: the cursor leaves while the file is read, and it still arrives.
    // It comes last, since the cursor is not brought back to the field after it.
    await page.evaluate(() => {
        const reading = Blob.prototype.arrayBuffer;
        let open;
        const gate = new Promise(resolve => { open = resolve; });
        Blob.prototype.arrayBuffer = async function () {
            await gate;
            return reading.call(this);
        };
        globalThis.droverCheckRead = () => {
            Blob.prototype.arrayBuffer = reading;
            open();
        };
    });
    const before = uploadedFiles.length;
    await field.focus();
    assert.equal(await paste([{ name: 'held.png', bytes: png, lastModified: longAgo }]), true);
    await page.keyboard.press('Tab');
    await page.evaluate(() => globalThis.droverCheckRead());
    await uploadsAre(before + 1, 'A paste read after the cursor left its field still goes to that conversation.');
    assert.equal(uploadedFiles[before].name, 'held.png');
    const heldChip = page.getByRole('button', { name: 'Remove held.png', exact: true });
    await heldChip.waitFor({ state: 'attached', timeout: 10000 });
    await heldChip.dispatchEvent('click');
    await heldChip.waitFor({ state: 'detached', timeout: 5000 });
}

// While a run is in progress Stop stands where Send was, and the options button below the field is still there. The
// sample bot holds a run once a message is sent, so this sends one, looks at both, and leaves the run unfinished. It runs
// before the file panels are opened, which cover the composer on a phone.
async function checkStopBounds(page, width) {
    const field = page.getByRole('textbox', { name: 'Message to Sample bot', exact: true });
    const { settled, close } = await composerRingCheck(page);
    try {
        await focusSettled(page);
        await field.focus();
        await page.keyboard.type('hold this run');
        // Send enables once the draft has reached the conversation, a frame after the keystrokes.
        await page.waitForFunction(() => {
            const send = document.querySelector('[aria-label="Send"]');
            return send && !send.disabled && send.getAttribute('aria-disabled') !== 'true';
        }, null, { timeout: 10000 });
        await page.getByRole('button', { name: 'Send', exact: true }).dispatchEvent('click');
        await page.getByRole('button', { name: 'Stop', exact: true }).waitFor({ state: 'attached', timeout: 10000 });
        await settled(`a run in progress at ${width} px`, ['Stop', 'More options']);

        const live = page.locator('[xamlautomationid="LiveStrip"]');
        await live.and(page.locator('[aria-label^="Thinking"]')).waitFor({ state: 'attached', timeout: 10000 });
        const bar = page.locator('[xamlautomationid="ConversationStatus"]');
        await bar.waitFor({ state: 'attached', timeout: 10000 });
        assert.doesNotMatch(await bar.innerText(), /thinking/i, 'The live strip owns the state when its ticker is on.');
    } finally {
        await close();
    }
}

async function checkQuietRoutine(page, width, theme) {
    await page.goto(`${origin}/bots/${botId}`);
    await page.locator('.uno-loader').waitFor({ state: 'hidden', timeout: 60000 });
    const routines = page.getByRole('button', { name: 'Routines, 1 routine', exact: true });
    // Clear of the phone's tab bar, which a click near the bottom edge would land on instead.
    const header = await showOnCanvas(page, routines, 120);
    await page.mouse.click(header.x + header.width / 2, header.y + header.height / 2);
    // The header can still sit low in the window, so the routine it opens is scrolled onto the canvas.
    const result = page.getByText('and finished quietly', { exact: false });
    for (let index = 0; index < 6 && !await result.isVisible(); index++) {
        await page.mouse.move(width / 2, 700);
        await page.mouse.wheel(0, 250);
        await page.waitForTimeout(400);
    }
    await result.waitFor({ state: 'visible', timeout: 8000 });
    await page.mouse.move(width / 2, 700);
    await page.mouse.wheel(0, 325);
    await page.waitForTimeout(450);
    await page.screenshot({ path: path.join(pictures, `quiet-routine-result-${width}-${theme}.png`) });
    await page.getByRole('button', { name: 'Change', exact: true }).dispatchEvent('click');
    const editor = page.getByRole('group', { name: 'Change routine', exact: true });
    await editor.waitFor({ state: 'attached', timeout: 5000 });
    const where = page.getByRole('combobox', { name: 'Where it answers', exact: true });
    await page.mouse.move(width / 2, 700);
    await page.mouse.wheel(0, 550);
    await page.waitForTimeout(400);
    await focusWhenSettled(page, where, 'Where it answers');
    await page.keyboard.press('Enter');
    await page.getByRole('option', { name: 'The main conversation', exact: true }).waitFor({ state: 'attached' });
    const quiet = page.getByRole('option', { name: 'Only when needed', exact: true });
    await quiet.waitFor({ state: 'attached' });
    await focusSettled(page);
    await page.screenshot({ path: path.join(pictures, `quiet-routine-options-${width}-${theme}.png`) });
    await page.keyboard.press('End');
    await quiet.press('Enter');
    const hint = page.getByText('Tell the bot what to report.', { exact: false });
    await hint.waitFor({ state: 'visible', timeout: 8000 });
    assert((await hint.boundingBox()).width <= width);
    await page.screenshot({ path: path.join(pictures, `quiet-routine-editor-${width}-${theme}.png`) });
    // The time is two choices and the zone a button that opens a sheet with a search.
    const hour = page.getByRole('combobox', { name: 'Hour', exact: true });
    await hour.waitFor({ state: 'attached', timeout: 5000 });
    assert.equal(await page.getByRole('textbox', { name: 'Time zone', exact: true }).count(), 0, 'the zone is chosen, not typed, while the list loads');
    await page.screenshot({ path: path.join(pictures, `routine-time-${width}-${theme}.png`) });
    const zone = page.getByRole('button', { name: /^Time zone, /u });
    await clickOnCanvas(page, zone);
    const search = page.getByRole('textbox', { name: 'Search time zones', exact: true });
    await search.waitFor({ state: 'attached', timeout: 5000 });
    await page.waitForTimeout(300);
    await page.screenshot({ path: path.join(pictures, `routine-time-zones-${width}-${theme}.png`) });
    await search.focus();
    await page.keyboard.type('abid');
    const abidjan = shown(page, 'Africa/Abidjan, UTC');
    await abidjan.waitFor({ state: 'attached', timeout: 5000 });
    await page.waitForTimeout(300);
    await page.screenshot({ path: path.join(pictures, `routine-time-zones-search-${width}-${theme}.png`) });
    // From the search box the first row is a Tab away, and Enter chooses it.
    await page.keyboard.press('Tab');
    await focusSettled(page);
    await page.keyboard.press('Enter');
    await page.waitForTimeout(500);
    await page.screenshot({ path: path.join(pictures, `routine-time-zone-chosen-${width}-${theme}.png`) });
    await page.getByRole('button', { name: 'Time zone, Africa/Abidjan, UTC', exact: true }).waitFor({ state: 'attached', timeout: 5000 });
    const [reply] = await Promise.all([
        page.waitForResponse(response => response.request().method() === 'PUT' && /\/schedules\//.test(response.url())),
        page.getByRole('button', { name: 'Save routine', exact: true }).dispatchEvent('click'),
    ]);
    assert(reply.ok());
    const { threadMode, timeZone } = reply.request().postDataJSON();
    assert.equal(threadMode, 'only_when_needed');
    assert.equal(timeZone, 'Africa/Abidjan');
    await editor.waitFor({ state: 'hidden' });
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Add a routine');
}

// The zone list and the time check both fail: the zone is typed, the form says so, and a change of time says it could not be checked.
async function checkRoutineFallback(page, width, theme, setScene) {
    setScene('routine-zones-failed');
    await page.goto(`${origin}/bots/${botId}?section=routines`);
    await page.locator('.uno-loader').waitFor({ state: 'hidden', timeout: 60000 });
    await clickOnCanvas(page, page.getByRole('button', { name: 'Add a routine', exact: true }));
    const typed = page.getByRole('textbox', { name: 'Time zone', exact: true });
    await showOnCanvas(page, typed);
    await shown(page, 'DroverHand could not load the list of time zones. Type a zone name.').waitFor({ state: 'attached', timeout: 10000 });
    await page.screenshot({ path: path.join(pictures, `routine-zones-failed-${width}-${theme}.png`) });
    const hour = page.getByRole('combobox', { name: 'Hour', exact: true });
    await focusWhenSettled(page, hour, 'Hour');
    await page.keyboard.press('Enter');
    const ten = page.getByRole('option', { name: '10', exact: true });
    await ten.waitFor({ state: 'attached' });
    await focusSettled(page);
    await page.keyboard.press('ArrowDown');
    await ten.press('Enter');
    const failure = page.locator('[id^="uno-semantics-"][aria-label^="DroverHand could not check this time."], [id^="uno-semantics-"][data-uno-standalone-text="true"]:text-matches("^DroverHand could not check this time\\.")').first();
    await showOnCanvas(page, failure);
    await page.screenshot({ path: path.join(pictures, `routine-check-failed-${width}-${theme}.png`) });
    setScene('quiet-routine');
}

async function checkDailyReview(page, width, theme) {
    await focusSettled(page);
    const add = page.getByRole('button', { name: 'Add a daily review', exact: true });
    await clickOnCanvas(page, add);
    const form = page.getByRole('group', { name: 'New daily review', exact: true });
    await form.waitFor({ state: 'attached' });
    const description = form.getByText('Checks your recent private chat for suggestions.', { exact: false });
    await showOnCanvas(page, description);
    assert.equal(await form.getByRole('combobox', { name: 'Where it answers', exact: true }).count(), 0);
    await page.screenshot({ path: path.join(pictures, `daily-review-editor-${width}-${theme}.png`) });

    const [reply] = await Promise.all([
        page.waitForResponse(response => response.request().method() === 'POST' && new URL(response.url()).pathname.endsWith('/schedules')),
        form.getByRole('button', { name: 'Add daily review', exact: true }).dispatchEvent('click'),
    ]);
    assert(reply.ok());
    const { threadMode, enabled, cron, prompt } = reply.request().postDataJSON();
    assert.equal(threadMode, 'daily_review');
    assert.equal(enabled, false);
    assert.equal(cron, '0 9 * * *');
    assert.match(prompt, /recent conversation/);
}

async function clickOnCanvas(page, element) {
    const box = await showOnCanvas(page, element);
    await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
    return box;
}

async function checkBotSectionState(page) {
    const name = /^Model(?:,|$)/;
    const cdp = await page.context().newCDPSession(page);
    const checkExpanded = async expected => {
        const button = page.getByRole('button', { name, expanded: expected });
        await button.waitFor({ state: 'attached' });
        const { nodes } = await cdp.send('Accessibility.getFullAXTree');
        const header = nodes.find(node => node.role?.value === 'button' && name.test(node.name?.value));
        const expanded = header?.properties?.find(property => property.name === 'expanded');
        assert.equal(expanded?.value.value, expected, 'Chromium exposes the disclosure state to assistive technology.');
        return button;
    };
    await clickOnCanvas(page, await checkExpanded(false));
    const expanded = await checkExpanded(true);
    await expanded.press('Enter');
    await checkExpanded(false);
    await cdp.detach();
}

async function showOnCanvas(page, element, bottomInset = 40) {
    await element.waitFor({ state: 'attached', timeout: 12000 });
    const viewport = page.viewportSize();
    const inViewport = box => {
        const x = box.x + box.width / 2;
        const y = box.y + box.height / 2;
        return x >= 0 && x <= viewport.width && y >= 48 && y <= viewport.height - bottomInset;
    };
    for (let index = 0; index < 12; index++) {
        let box = await element.boundingBox();
        if (!box) {
            await page.waitForTimeout(400);
            continue;
        }
        if (inViewport(box)) {
            box = await settledCanvasBounds(page, element);
            if (inViewport(box)) {
                return box;
            }
        }

        const x = box.x + box.width / 2;
        const y = box.y + box.height / 2;
        await page.mouse.move(Math.max(5, Math.min(viewport.width - 5, x)), viewport.height / 2);
        await page.mouse.wheel(0, y > viewport.height - bottomInset ? 250 : -250);
        await page.waitForTimeout(400);
    }
    throw new Error('Control did not scroll into view');
}

// Scroll and layout can still move a control after its first bounds enter the viewport.
async function settledCanvasBounds(page, element) {
    const deadline = Date.now() + 10000;
    let previous;
    let since = Date.now();
    while (true) {
        // Resolve the locator again because the browser accessibility tree can replace a node during layout.
        const rectangle = await element.boundingBox();
        const bounds = JSON.stringify(rectangle);
        if (!rectangle || previous !== bounds) {
            previous = bounds;
            since = Date.now();
        }
        if (rectangle && Date.now() - since >= 300) {
            return rectangle;
        }
        assert(Date.now() < deadline, `The control did not keep a stable position: ${element}.`);
        await page.waitForTimeout(50);
    }
}

async function checkBotSectionKeepsPosition(page, title, summary, body) {
    await page.goto(`${origin}/bots/${botId}`);
    await page.locator('.uno-loader').waitFor({ state: 'hidden', timeout: 60000 });
    const closed = page.getByRole('button', { name: summary, exact: true });
    const before = await showOnCanvas(page, closed, page.viewportSize().height / 3);
    const offset = await closed.evaluate(button => button.closest('.uno-semantic-scroll-port')?.scrollTop);
    assert.ok(offset > 0, `${title} was reached by scrolling the bot editor.`);
    await page.mouse.click(before.x + before.width / 2, before.y + before.height / 2);
    await body.waitFor({ state: 'visible', timeout: 10000 });
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));

    const after = await page.getByRole('button', { name: title, exact: true }).boundingBox();
    assert.ok(after && Math.abs(after.y - before.y) <= 4,
        `${title}'s header moved from ${before.y}px to ${after?.y}px on first expansion.`);
}

async function checkBotRequests(page, width, theme) {
    const accepts = page.getByLabel('Accept requests from other bots', { exact: true });
    await accepts.press('Space');
    const save = page.getByRole('button', { name: 'Save changes', exact: true });
    const enabledAt = Date.now() + 15000;
    let enabled = false;
    while (Date.now() < enabledAt) {
        if (await save.isEnabled()) {
            enabled = true;
            break;
        }
        await page.waitForTimeout(100);
    }
    assert(enabled, `The accept requests change did not make the bot editor dirty (checked: ${await accepts.getAttribute('aria-checked')}). ${errors.join('\n')}`);
    const [reply] = await Promise.all([
        page.waitForResponse(response => response.request().method() === 'PUT'
            && new URL(response.url()).pathname === `/api/spaces/${spaceId}/bots/${botId}/definition`),
        save.dispatchEvent('click'),
    ]);
    assert(reply.ok());
    assert.equal(reply.request().postDataJSON().acceptsBotRequests, false,
        'Incoming bot requests default on and the editor can opt out');
    await save.waitFor({ state: 'hidden' });
    await page.reload();
    await page.locator('.uno-loader').waitFor({ state: 'hidden', timeout: 60000 });
    await accepts.waitFor({ state: 'visible' });
    await page.waitForFunction(() => {
        const box = document.querySelector('[aria-label="Accept requests from other bots"]')?.getBoundingClientRect();
        return box && box.top > 0 && box.bottom < window.innerHeight - 60;
    });
    await page.screenshot({ path: path.join(pictures, `bot-editor-limits-off-${width}-${theme}.png`) });
}

async function checkLeavingWithEdits(page, address) {
    const instructions = page.getByRole('textbox', { name: 'Instructions', exact: true });
    const leavePrompt = page.getByRole('heading', { name: 'Leave without saving', exact: true });
    const editorUrl = page.url();
    await instructions.focus();
    await page.keyboard.type('Sample edit. ');
    const deadline = Date.now() + 15000;
    let typed = '';
    while (Date.now() < deadline) {
        typed = await instructions.inputValue();
        if (typed.includes('Sample edit. ')) {
            break;
        }
        await page.waitForTimeout(100);
    }
    assert(typed.includes('Sample edit. '), `Instructions did not take the edit. The field held ${JSON.stringify(typed)}.`);
    // The save words are not in the accessibility tree. The save button enables only once the editor is dirty.
    const save = page.getByRole('button', { name: 'Save changes', exact: true });
    const enabledAt = Date.now() + 15000;
    let enabled = false;
    while (Date.now() < enabledAt) {
        if (await save.isEnabled()) {
            enabled = true;
            break;
        }
        await page.waitForTimeout(100);
    }
    assert(enabled, `The edit did not make the bot editor dirty. ${errors.join('\n')}`);

    await page.goBack();
    await leavePrompt.waitFor({ state: 'attached', timeout: 15000 });
    await page.waitForURL(editorUrl);
    await page.getByRole('button', { name: 'Stay here', exact: true }).dispatchEvent('click');
    await leavePrompt.waitFor({ state: 'detached' });
    assert.equal(page.url(), editorUrl, 'Staying keeps the address of the editor.');
    assert((await instructions.inputValue()).includes('Sample edit. '), 'Staying keeps the edits.');

    const closing = page.waitForEvent('dialog');
    await page.evaluate(() => setTimeout(() => location.reload()));
    const asked = await closing;
    assert.equal(asked.type(), 'beforeunload');
    await asked.dismiss();
    await page.waitForTimeout(300);
    assert.equal(page.url(), editorUrl, 'Declining the browser prompt keeps the page.');

    await page.goBack();
    await leavePrompt.waitFor({ state: 'attached', timeout: 5000 });
    await page.getByRole('button', { name: 'Leave', exact: true }).dispatchEvent('click');
    await page.waitForFunction(() => document.title.startsWith('Crew'), null, { timeout: 15000 });
    assert(!page.url().endsWith(address), 'Leaving goes to where the person was going.');

    let prompts = 0;
    const count = dialog => {
        prompts++;
        return dialog.accept();
    };
    page.on('dialog', count);
    await page.reload();
    await page.locator('.uno-loader').waitFor({ state: 'hidden', timeout: 60000 });
    await page.waitForFunction(() => document.title.startsWith('Crew'), null, { timeout: 15000 });
    page.off('dialog', count);
    assert.equal(prompts, 0, 'With nothing unsaved, reloading asks nothing.');
}

// A press with the pointer puts the caret where it landed, so the words typed next go in there and not where the
// caret stood before. The field holds one line: a press past its last word is its end, a press at its left edge its
// start, and a press a few letters in is inside its first word. The field is left holding what it held.
async function checkPointerPlacesCaret(page, field) {
    const name = await field.getAttribute('aria-label');
    const held = await field.inputValue();
    const multiline = await field.evaluate(element => element instanceof HTMLTextAreaElement);
    const holds = async (expected, what) => {
        const deadline = Date.now() + 10000;
        let value = await field.inputValue();
        while (value !== expected && Date.now() < deadline) {
            await page.waitForTimeout(100);
            value = await field.inputValue();
        }
        assert.equal(value, expected, `${name}: ${what}`);
    };
    const pressAt = async fromLeft => {
        const box = await showOnCanvas(page, field);
        const x = fromLeft === null ? box.x + box.width - 12 : box.x + fromLeft;
        await page.mouse.click(x, multiline ? box.y + 18 : box.y + box.height / 2);
        await focusSettled(page);
    };

    await pressAt(null);
    await page.keyboard.type('End');
    await holds(`${held}End`, 'a press past the last word puts the caret at the end.');
    await pressAt(4);
    await page.keyboard.type('Start');
    await holds(`Start${held}End`, 'a press at the left edge moves the caret to the start.');
    await pressAt(null);
    await page.keyboard.type('Last');
    await holds(`Start${held}EndLast`, 'a second press past the last word moves the caret back to the end.');

    await page.keyboard.press('ControlOrMeta+A');
    await page.keyboard.type(held);
    await holds(held, 'the field takes back what it held.');
    await pressAt(32);
    await page.keyboard.type('|');
    const deadline = Date.now() + 10000;
    while (!(await field.inputValue()).includes('|') && Date.now() < deadline) {
        await page.waitForTimeout(100);
    }
    const inside = (await field.inputValue()).indexOf('|');
    const firstWord = held.search(/\s|$/);
    assert(inside > 0 && inside < firstWord,
        `${name}: a press inside the first word puts the caret there. The field held ${JSON.stringify(await field.inputValue())}.`);

    await page.keyboard.press('ControlOrMeta+A');
    await page.keyboard.type(held);
    await holds(held, 'the field takes back what it held.');
}

// The Instructions editor scrolls its sixty lines inside four visible rows. Click near the bottom
// after leaving the field, then verify the caret against the original lines, including the hidden ones.
async function checkPointerPlacesCaretInTallField(page) {
    const field = page.getByRole('textbox', { name: 'Instructions', exact: true });
    const held = await field.inputValue();
    const count = 60;
    const original = await showOnCanvas(page, field);
    await fillInto(page, field, Array.from({ length: count }, (_, index) => `Line ${index + 1}.`).join('\n'));
    await field.press('ControlOrMeta+End');
    await focusSettled(page);
    await page.getByRole('textbox', { name: 'Name', exact: true }).focus();
    await focusSettled(page);
    const box = await showOnCanvas(page, field);
    assert.equal(box.height, original.height, 'Long instructions scroll within the configured rows.');
    const pressed = count - 2;
    await page.mouse.click(box.x + box.width / 2, box.y + box.height * 0.62);
    await focusSettled(page);
    await page.keyboard.type('|');
    const deadline = Date.now() + 10000;
    while (!(await field.inputValue()).includes('|') && Date.now() < deadline) {
        await page.waitForTimeout(100);
    }
    const typedIn = (await field.inputValue()).split('\n').findIndex(line => line.includes('|'));
    assert(Math.abs(typedIn - pressed) <= 1,
        `A press on line ${pressed + 1} of a tall field put the typed words on line ${typedIn + 1}.`);

    await page.keyboard.press('ControlOrMeta+A');
    await page.keyboard.type(held);
    assert.equal(await field.inputValue(), held, 'The tall field takes back what it held.');
}

// A new bot opens as a draft: nothing is stored until it is saved, so leaving it asks first and creates no bot.
async function checkLeavingNewBot(page, titleBefore, createdBots) {
    const leavePrompt = page.getByRole('heading', { name: 'Leave without saving', exact: true });
    await page.getByRole('button', { name: 'Make bot', exact: true }).waitFor({ state: 'attached', timeout: 15000 });
    assert.equal(createdBots(), 0, 'Opening a new bot stores nothing.');

    await page.goBack();
    await leavePrompt.waitFor({ state: 'attached', timeout: 15000 });
    assert.equal(createdBots(), 0, 'Being asked about leaving stores nothing.');
    await page.getByRole('button', { name: 'Leave', exact: true }).dispatchEvent('click');
    // Leaving by a step back goes to the screen that was open before the draft.
    await page.waitForFunction(title => document.title === title, titleBefore, { timeout: 15000 });
    assert.equal(createdBots(), 0, 'Leaving an unsaved new bot creates no bot.');
}

// A password manager knows the sign-in and account fields by their autocomplete names, and a field the server limits
// stops taking letters at that limit without an error.
async function checkFieldHints(page, name) {
    const hints = name === 'sign-in'
        ? [['Email', 'username'], ['Password', 'current-password']]
        : [['Email', 'username'], ['Password', 'new-password']];
    for (const [label, autofill] of hints) {
        const field = page.getByLabel(label, { exact: true });
        await field.waitFor({ state: 'attached' });
        assert.equal(await field.getAttribute('autocomplete'), autofill, `${name}: ${label} is not named ${autofill}`);
    }
    if (name === 'account') {
        // FieldLimits.DisplayName in src/Drover.Contracts/FieldLimits.cs.
        const limit = 200;
        const field = page.getByLabel('Your name', { exact: true });
        const words = await page.evaluate(() => document.body.innerText);
        await field.focus();
        await page.keyboard.type('n'.repeat(limit + 5));
        await page.waitForFunction(limit => document.activeElement?.value?.length === limit, limit, { timeout: 5000 });
        await page.waitForTimeout(300);
        assert.equal(await page.evaluate(() => document.body.innerText), words, 'Typing past the limit changed what the page says.');
    }
}

// What opens beside the conversation is opened from the one menu in its header, at every width.
// A screen that has just opened puts focus on its first control a frame or two later. A person cannot act before
// that happens, so a check waits for it too: focus must stay on one element for 300 ms.
async function focusSettled(page) {
    await page.waitForFunction(() => {
        const now = performance.now();
        if (window.droverFocus?.element !== document.activeElement) {
            window.droverFocus = { element: document.activeElement, since: now };
        }

        return now - window.droverFocus.since >= 300;
    }, null, { polling: 50 });
}

// Focus lands a frame or two after a screen opens, and the list can move it again. A person acts once focus settles,
// so a check does too: only the exact control that owns keyboard focus receives the key.
async function focusWhenSettled(page, target, what) {
    const deadline = Date.now() + 10000;
    while (true) {
        await target.focus();
        await focusSettled(page);
        if (await target.evaluate(element => element === document.activeElement)) {
            return;
        }

        assert(Date.now() < deadline, `${what} did not keep keyboard focus.`);
    }
}

async function openBeside(page, name) {
    await focusSettled(page);
    await page.getByRole('button', { name: 'More about Sample bot' }).dispatchEvent('click');
    await page.getByRole('menuitem', { name, exact: true }).dispatchEvent('click');
}

async function checkWorkspacePanels(page, width, theme) {
    const crew = page.getByLabel('Resize the crew sidebar', { exact: true });
    const right = page.getByLabel('Resize the right panel', { exact: true });
    const close = page.getByRole('link', { name: 'Close the activity', exact: true });
    const composer = page.getByRole('textbox', { name: 'Message to Sample bot', exact: true });
    const emptyActivity = page.getByRole('heading', { name: 'Nothing has run in this conversation yet', exact: true });

    if (width === 360) {
        assert.equal(await crew.count(), 0);
        assert.equal(await right.count(), 0);
        await openBeside(page, 'Activity');
        await emptyActivity.waitFor({ state: 'attached' });
        await composer.waitFor({ state: 'detached', timeout: 10000 });
        assert.equal(await composer.count(), 0);
        await page.screenshot({ path: path.join(pictures, `conversation-activity-${width}-${theme}.png`) });
        await close.dispatchEvent('click');
        await composer.waitFor({ state: 'attached' });
        return;
    }

    const initial = await boxOf(page, crew, box => box.width > 0 && box.height > 0);
    assert(initial.x + initial.width <= 353, 'The default navigation and chat list leave room for the conversation.');
    await openBeside(page, 'Activity');
    await emptyActivity.waitFor({ state: 'attached' });

    async function bounds(control) {
        await control.waitFor({ state: 'visible' });
        const box = await control.boundingBox();
        assert(box, `Missing bounds for ${control}`);
        return box;
    }

    async function drag(divider, offset) {
        const before = await bounds(divider);
        const x = before.x + before.width / 2;
        const y = before.y + before.height / 2;
        await page.mouse.move(x, y);
        await page.mouse.down();
        await page.mouse.move(x + offset, y, { steps: 8 });
        await page.mouse.up();
        await page.waitForFunction(({ label, before }) => {
            const divider = document.querySelector(`[aria-label="${label}"]`);
            return divider && divider.getBoundingClientRect().x < before - 20;
        }, { label: await divider.getAttribute('aria-label'), before: before.x });
    }

    await page.setViewportSize({ width: 867, height: 720 });
    await crew.waitFor({ state: 'detached' });
    await composer.waitFor({ state: 'visible' });
    assert((await bounds(right)).x >= 399, 'The conversation remains beside details on an unfolded display');
    await page.screenshot({ path: path.join(pictures, `conversation-activity-867-${theme}.png`) });
    await page.setViewportSize({ width, height: 1000 });
    await drag(crew, -56);
    await drag(right, -180);
    const narrow = await bounds(right);
    const leftDivider = await bounds(crew);
    assert(narrow.x - (leftDivider.x + leftDivider.width) >= 399, 'The drag squeezed the conversation below 400 px.');

    // The currently focused divider moves right by one keyboard step and respects the drag bounds.
    await page.keyboard.press('ArrowRight');
    await page.waitForFunction(x => document.querySelector('[aria-label="Resize the right panel"]')
        .getBoundingClientRect().x > x + 10, narrow.x);

    const edge = (await bounds(right)).x;

    await page.screenshot({ path: path.join(pictures, `conversation-activity-${width}-${theme}.png`) });
    await close.dispatchEvent('click');
    await page.waitForURL(url => url.pathname.endsWith(`/talk/${botId}`));
    await right.waitFor({ state: 'detached' });
    await openBeside(page, 'Activity');
    await page.waitForURL('**/activity');
    await page.waitForFunction(x => {
        const box = document.querySelector('[aria-label="Resize the right panel"]')?.getBoundingClientRect();
        return box && box.width > 0 && Math.abs(box.x - x) <= 1;
    }, edge);
}

async function checkHtmlPreviewContainment(page, previewFrameRequests, revokedPreviewGrants, getBeaconCount) {
    previewFrameRequests.length = 0;
    revokedPreviewGrants.length = 0;
    await openBeside(page, 'Files');
    const previewButton = page.getByRole('button', { name: 'Preview report.html', exact: true });
    await previewButton.waitFor({ state: 'attached', timeout: 5000 });
    const frameUrl = `${previewOrigin}/preview/file?grant=sample-grant`;
    const navigated = page.waitForEvent('framenavigated', {
        predicate: candidate => candidate.url() === frameUrl,
        timeout: 5000,
    });
    await previewButton.dispatchEvent('click');
    const frame = await navigated;

    const iframe = page.locator('iframe[title="Preview of report.html"]');
    await iframe.waitFor({ state: 'attached', timeout: 5000 });
    const attributes = await iframe.evaluate(element => ({
        allow: element.getAttribute('allow'),
        credentialless: element.getAttribute('credentialless'),
        referrerpolicy: element.getAttribute('referrerpolicy'),
        sandbox: element.getAttribute('sandbox'),
        src: element.getAttribute('src'),
    }));
    assert.deepEqual(attributes, {
        allow: '',
        credentialless: '',
        referrerpolicy: 'no-referrer',
        sandbox: '',
        src: `${previewOrigin}/preview/file?grant=sample-grant`,
    });

    assert(frame, 'Expected the sandboxed preview iframe to navigate to the second origin.');
    await frame.locator('#preview-heading').waitFor({ state: 'attached', timeout: 5000 });
    assert.equal(await frame.locator('#preview-heading').innerText(), 'Quarterly report');

    assert.equal(previewFrameRequests.length, 1);
    assert.equal(previewFrameRequests[0].url, '/preview/file?grant=sample-grant');
    assert.equal(previewFrameRequests[0].cookie, '');
    assert.equal(previewFrameRequests[0].referer, '');

    const probe = await frame.evaluate(() => {
        const check = action => {
            try {
                action();
                return 'allowed';
            } catch (error) {
                return error?.name || String(error);
            }
        };
        return {
            origin: window.origin,
            scriptRan: Boolean(window.__ran),
            parentAccess: check(() => window.parent.document.title),
            cookieAccess: check(() => document.cookie),
            storageAccess: check(() => window.localStorage.getItem('drover.theme')),
        };
    });
    assert.deepEqual(probe, {
        origin: 'null',
        scriptRan: false,
        parentAccess: 'SecurityError',
        cookieAccess: 'SecurityError',
        storageAccess: 'SecurityError',
    });
    assert.equal(getBeaconCount(), 0, 'The sandboxed HTML preview must make zero external network requests.');

    const revoked = page.waitForResponse(response => response.request().method() === 'POST'
        && new URL(response.url()).pathname === `/api/spaces/${spaceId}/files/${htmlFileId}/preview/revoke`);
    await page.getByRole('button', { name: 'Close', exact: true }).dispatchEvent('click');
    await iframe.waitFor({ state: 'detached', timeout: 5000 });
    await revoked;
    assert.deepEqual(revokedPreviewGrants, ['sample-grant']);
}

function previewRequestCount(requestPath) {
    return previewApiRequests.filter(request => request.method === 'GET' && request.path === requestPath).length;
}

// Playwright waits that have no timeout of their own, such as a download's file, fail here instead of hanging the check.
async function withDeadline(promise, milliseconds, what) {
    let timer;
    const late = new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error(`Timed out after ${milliseconds} ms waiting for ${what}.`)), milliseconds);
    });
    try {
        return await Promise.race([promise, late]);
    } finally {
        clearTimeout(timer);
    }
}

// Drawn words belong to a semantic element: its accessible name, or its own content when it is standalone text.
// The polite announcer repeats words in a separate div, so it is never a match.
function shown(page, words) {
    // Words can hold quotation marks, which would end the selector's string early.
    const quoted = words.replaceAll('\\', '\\\\').replaceAll('"', '\\"');
    const named = `[id^="uno-semantics-"][aria-label="${quoted}"]`;
    const drawn = `[id^="uno-semantics-"][data-uno-standalone-text="true"]:text-is("${quoted}")`;
    return page.locator(`${named}, ${drawn}`);
}

async function checkModelCatalog(page, width, theme) {
    const button = name => page.getByRole('button', { name, exact: true });
    const provider = button('Models for Sample connection');
    const search = page.getByRole('textbox', { name: 'Search models', exact: true });
    await focusWhenSettled(page, provider, 'Models for Sample connection');
    await page.keyboard.press('Enter');
    await search.waitFor({ state: 'attached', timeout: 10000 });
    await button('More for Sample connection').press('Enter');
    await page.getByRole('menuitem', { name: 'Refresh models', exact: true }).waitFor({ state: 'visible' });
    assert.equal(await search.count(), 1, 'Managing the connection leaves the catalog open.');
    await page.keyboard.press('Escape');
    await page.getByRole('menuitem', { name: 'Refresh models', exact: true }).waitFor({ state: 'detached' });
    await clickOnCanvas(page, provider);
    await search.waitFor({ state: 'detached', timeout: 10000 });
    await focusWhenSettled(page, provider, 'Models for Sample connection');
    await page.keyboard.press('Enter');
    await search.waitFor({ state: 'attached', timeout: 10000 });
    const first = button(`Edit ${longModelName}`);
    const next = button('Next models');
    const last = button(`Edit ${batchName(pickerBatchSize - 1)}`);
    await first.waitFor({ state: 'attached' });
    await waitForShown(page, 'Missing');
    await waitForShown(page, 'Reads pictures');
    assert.equal(await last.count(), 0, 'A large catalog renders one page at a time.');
    for (const control of [search, next, first, button(`Edit ${batchName(1)}`)]) {
        const bounds = await boxOf(page, control);
        assert(bounds.x >= 0 && bounds.x + bounds.width <= width + 1, 'Model search and editing fit the viewport.');
    }
    await waitForShown(page, '1–10 of 120');
    await page.screenshot({ path: path.join(pictures, `model-catalog-open-${width}-${theme}.png`) });
    await next.press('Enter');
    await waitForShown(page, '11–20 of 120');
    await first.waitFor({ state: 'detached' });
    await button('Previous models').press('Enter');
    await first.waitFor({ state: 'attached' });

    await fillInto(page, search, 'no sample model by that name');
    await waitForShown(page, 'No matching models. Try another name or ID.');
    await fillInto(page, search, 'sample-vendor/sample-batch-120');
    await last.waitFor({ state: 'attached' });
    assert.equal(await first.count(), 0);
    await clickOnCanvas(page, last);
    const field = page.getByRole('textbox', { name: 'Context size (tokens)', exact: true });
    await field.waitFor({ state: 'attached' });
    assert.equal(await field.inputValue(), '128000', 'Editing opens the chosen model with its provider value.');
    await page.screenshot({ path: path.join(pictures, `model-settings-${width}-${theme}.png`) });
    await page.keyboard.press('Escape');
    await field.waitFor({ state: 'detached' });
    await last.waitFor({ state: 'attached' });
    assert.equal(await search.inputValue(), 'sample-vendor/sample-batch-120', 'Closing the editor keeps the filter.');
    await fillInto(page, search, 'Sample batch 002');
    await button('Edit Sample batch 002').waitFor({ state: 'attached' });
    assert.equal(await last.count(), 0, 'Search matches the displayed name and the full model ID.');

    const more = button('More for Sample connection');
    const remove = page.getByRole('menuitem', { name: 'Remove', exact: true });
    await more.press('Enter');
    await remove.waitFor({ state: 'visible' });
    await focusSettled(page);
    await page.keyboard.press('ArrowUp');
    await focusSettled(page);
    assert(await remove.evaluate(item => item === document.activeElement), 'Up wraps to Remove.');
    await page.keyboard.press('Enter');
    await waitForShown(page, 'Its key is deleted from this server.');
    await page.screenshot({ path: path.join(pictures, `model-remove-${width}-${theme}.png`) });
    await page.keyboard.press('Escape');
    await button('Cancel').waitFor({ state: 'detached' });
    await clickOnCanvas(page, more);
    await clickOnCanvas(page, remove);
    await clickOnCanvas(page, button('Remove'));
    await waitForShown(page, 'Removed Sample connection.');
    assert.equal(await provider.count(), 0, 'Removing the connection removes its card.');
    assert.equal(await search.count(), 0, 'Removing the connection closes its catalog.');
}

async function checkDecisionSummary(page) {
    for (const text of ['TypeSafe', 'jev-latest', 'Key stored', 'Connected']) await waitForShown(page, text);
}

async function checkRuleChecks(page, width, theme, finishTest) {
    const capture = name => page.screenshot({ path: path.join(pictures, `rule-checks-${name}-${width}-${theme}.png`) });
    const button = name => page.getByRole('button', { name, exact: true });
    const connect = button('Connect a decision model');
    const provider = page.getByRole('combobox', { name: 'Provider', exact: true });
    const key = page.getByLabel('API key', { exact: true });
    const model = page.getByRole('textbox', { name: 'Model', exact: true });
    const payload = randomUUID();
    const decisionUpdate = () => page.waitForRequest(
        sent => sent.method() === 'PUT' && new URL(sent.url()).pathname.endsWith('/decision-model'));

    await page.getByRole('heading', { name: 'Decision model', exact: true }).waitFor({ state: 'attached' });
    await connect.waitFor({ state: 'attached' });
    await capture('empty');
    await connect.press('Enter');
    await provider.waitFor({ state: 'attached' });
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Provider');
    await page.keyboard.press('Tab');
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'API key');
    assert.equal(await model.inputValue(), 'jev-latest');
    assert.equal(await page.getByLabel('Account ID', { exact: true }).count(), 0);
    await capture('form');
    const formFits = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
    assert(formFits, 'Rule checks must not add horizontal overflow');
    for (const control of [provider, key, model, button('Test')]) {
        const bounds = await control.boundingBox();
        assert(bounds && bounds.x >= 0 && bounds.x + bounds.width <= width + 1,
            'Decision model form controls must fit in the window');
    }
    await focusSettled(page);
    await key.fill(payload);
    assert(await key.inputValue() === payload, 'The key field must keep the pasted value');
    const request = decisionUpdate();
    await key.press('Enter');
    const { apiKey, ...connectionDraft } = (await request).postDataJSON();
    assert(apiKey === payload, 'Test must send the key typed into the decision model form');
    assert.deepEqual(connectionDraft, {
        kind: 'typesafe', address: null, account: null, model: 'jev-latest', inputPricePerMillion: null,
    });
    await waitForShown(page, 'Testing the decision model.');
    await capture('testing');
    finishTest();
    await waitForShown(page, 'The sample provider refused the key. Check the key and try again.');
    assert.equal(await key.inputValue(), payload);
    await capture('failed');

    const retry = decisionUpdate();
    await key.press('Enter');
    assert((await retry).postDataJSON().apiKey === payload, 'Keyboard submit must send the retained key');
    await waitForShown(page, 'Connected. Answered in 37 ms.');
    await provider.waitFor({ state: 'detached' });
    const fastMode = page.getByLabel('Fast computer use', { exact: true });
    for (const enabled of [true, false]) {
        const saved = page.waitForResponse(response => response.request().method() === 'PUT'
            && new URL(response.url()).pathname.endsWith('/decision-model/fast-computer-use'));
        if (enabled) {
            const box = await showOnCanvas(page, fastMode);
            await page.mouse.click(box.x + 20, box.y + box.height / 2);
        } else {
            await fastMode.press('Space');
        }
        const response = await saved;
        assert(response.ok());
        assert.deepEqual(response.request().postDataJSON(), { enabled });
        await fastMode.and(page.locator(`[aria-pressed="${enabled}"][aria-disabled="false"]`))
            .waitFor({ state: 'attached' });
    }
    await capture('connected');
    await button('Replace key').press('Enter');
    const newKey = page.getByLabel('New key', { exact: true });
    assert.equal(await newKey.inputValue(), '');
    await capture('replace-key');
    await page.keyboard.press('Escape');
    await newKey.waitFor({ state: 'detached' });
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Replace key');

    await button('Disconnect').press('Enter');
    await waitForShown(page, '2 rules will stop being checked.');
    await capture('disconnect');
    await button('Keep connection').press('Enter');
    // The connected line stays on the page under the dialog. Wait until the dialog's words are gone before
    // pressing Disconnect again, or that press confirms the dialog that is still open.
    await shown(page, '2 rules will stop being checked.').waitFor({ state: 'detached', timeout: 10000 });
    await checkDecisionSummary(page);
    await button('Disconnect').press('Enter');
    await waitForShown(page, '2 rules will stop being checked.');
    await button('Disconnect').last().press('Enter');
    await connect.waitFor({ state: 'attached' });
}

async function waitForShown(page, words) {
    await shown(page, words).waitFor({ state: 'attached', timeout: 10000 });
}

async function waitForPreviewLoaded(page) {
    await shown(page, 'Loading preview.').waitFor({ state: 'detached', timeout: 10000 });
}

async function checkMediaDialog(page, width, theme) {
    const address = page.url();
    const play = page.getByRole('button', { name: `Play ${sampleAudio.name}`, exact: true });
    await play.waitFor({ state: 'attached' });
    await play.press('Enter');
    const player = page.locator(`audio[aria-label="Player for ${sampleAudio.name}"]`);
    await player.waitFor({ state: 'visible' });
    await page.waitForFunction(name => {
        const audio = document.querySelector(`audio[aria-label="Player for ${name}"]`);
        return audio?.readyState >= HTMLMediaElement.HAVE_METADATA && audio.duration > 0;
    }, sampleAudio.name);
    assert.equal(await player.evaluate(audio => audio.paused), true, 'Playback waits for the person to press Play.');
    await player.evaluate(audio => audio.play());
    await page.waitForFunction(name =>
        document.querySelector(`audio[aria-label="Player for ${name}"]`).currentTime > 0, sampleAudio.name);
    assert.equal(page.url(), address);
    const saved = page.waitForEvent('download');
    await page.getByRole('button', { name: `Download ${sampleAudio.name}`, exact: true }).press('Enter');
    const download = await saved;
    assert.equal(download.suggestedFilename(), sampleAudio.name);
    assert.deepEqual(await fs.readFile(await download.path()), sampleAudioBytes);
    await page.screenshot({ path: path.join(pictures, `media-player-${width}-${theme}.png`) });
    await page.keyboard.press('Escape');
    await player.waitFor({ state: 'detached' });
    assert.equal(page.url(), address);
}

async function checkPictureDialog(page, surface, file, width, theme) {
    const address = page.url();
    const opener = surface.getByRole('button', { name: `View ${file.name}`, exact: true });
    // Use the button coordinates. Uno's canvas receives the pointer event above its semantic button.
    const target = await showOnCanvas(page, opener);
    assert(target.width >= 32 && target.height >= 32, 'A tiny picture still has a full pointer target.');
    const link = await surface.getByRole('link', { name: `Download ${file.name}`, exact: true }).boundingBox();
    assert(link && link.y >= target.y + target.height - 1, 'The download link stays below the picture.');
    await page.mouse.click(target.x + target.width / 2, target.y + target.height / 2);
    const download = page.getByRole('button', { name: `Download ${file.name}`, exact: true });
    await download.waitFor({ state: 'attached' });
    const zoomIn = page.getByRole('button', { name: 'Zoom in', exact: true });
    const zoomOut = page.getByRole('button', { name: 'Zoom out', exact: true });
    const fit = page.getByRole('button', { name: 'Fit picture', exact: true });
    await zoomIn.waitFor({ state: 'attached' });
    assert.equal(await zoomOut.isDisabled(), true, 'A picture opens fitted.');
    assert.equal(await fit.isDisabled(), true, 'Fit is unavailable while the whole picture already shows.');
    await zoomIn.press('Enter');
    assert.equal(await zoomOut.isEnabled(), true, 'Zoom in changes the view.');
    assert.equal(await fit.isEnabled(), true, 'An enlarged picture can return to fit.');
    await page.keyboard.press('ArrowRight');
    await page.screenshot({ path: path.join(pictures, `picture-viewer-zoomed-${width}-${theme}.png`) });
    await fit.press('Enter');
    assert.equal(await fit.isDisabled(), true, 'Fit returns the picture to its opening view.');
    await page.keyboard.press('Escape');
    await download.waitFor({ state: 'detached' });
    assert.equal(page.url(), address);
}

async function checkSingleInlinePicture(surface, file) {
    const image = surface.getByRole('img', { name: file.name, exact: true });
    await image.waitFor({ state: 'attached', timeout: 10000 });
    assert.equal(await image.count(), 1, `${file.name} has one inline picture.`);
    assert.equal(await surface.getByRole('button', { name: `Preview ${file.name}`, exact: true }).count(), 0);
    await surface.getByRole('link', { name: `Download ${file.name}`, exact: true })
        .waitFor({ state: 'attached', timeout: 10000 });
}

// The exact search request, registered before the typing that triggers it. The hybrid text field updates its value
// from real key events, so a request carrying the words is the proof that the query reached the app.
function searchResponseFor(page, words) {
    return page.waitForResponse(response =>
        response.request().method() === 'POST'
        && new URL(response.url()).pathname === `/api/spaces/${spaceId}/threads/search`
        && (response.request().postDataJSON()?.query ?? null) === words,
    { timeout: 15000 });
}

async function typeSearch(page, box, words) {
    const response = searchResponseFor(page, words);
    await box.focus();
    await page.keyboard.press('ControlOrMeta+A');
    await page.keyboard.type(words);
    await page.keyboard.press('Enter');
    return await response;
}

// Exercises keyboard navigation across the picker's rendered windows and the actual answer request.
async function checkCardResponse(page, width, theme, picker) {
    const posted = () => page.waitForRequest(request => request.method() === 'POST'
        && new URL(request.url()).pathname === `/api/spaces/${spaceId}/threads/${thread.id}/messages`);
    if (picker) {
        await page.getByRole('heading', { name: '[Sample report](https://example.test)', exact: true }).waitFor({ state: 'attached' });
        const input = page.getByRole('textbox', { name: 'Your answer', exact: true });
        await input.waitFor({ state: 'hidden' });
        const firstChoice = page.getByRole('radio', { name: firstPickerChoice, exact: true });
        await firstChoice.waitFor({ state: 'attached' });
        assert.ok(await page.getByRole('radio').count() <= 30, 'Only the first window of choices is drawn.');
        const otherChoice = page.getByRole('radio', { name: 'Something else', exact: true });
        await firstChoice.press('End');
        await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Something else',
            null, { timeout: 10000 });

        await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
        assert.equal(await otherChoice.evaluate(option => option === document.activeElement), true, 'Focus stays on the newly drawn option.');
        assert.ok(await page.getByRole('radio').count() <= 30, 'The final window of choices is also bounded.');
        await page.keyboard.press('Space');
        await input.waitFor({ state: 'visible' });
        await page.screenshot({ path: path.join(pictures, `card-picker-other-${width}-${theme}.png`) });
        await input.press('Escape');
        await input.waitFor({ state: 'hidden' });
        await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Something else');
        await page.keyboard.press('ArrowUp');
        await page.waitForFunction(label => document.activeElement?.getAttribute('aria-label') === label, lastPickerChoice);
        const request = posted();
        await page.getByRole('button', { name: 'Send answer', exact: true }).press('Enter');
        const body = (await request).postDataJSON();
        assert.equal(body.text ?? null, null);
        assert.deepEqual(body.answer.choices, [pickerCard.choices.length - 1]);
        assert.equal(body.answer.toolCallId, pickerCall);
        await waitForShown(page, `You chose ${lastPickerChoice}.`);
        await page.screenshot({ path: path.join(pictures, `card-picker-answered-${width}-${theme}.png`) });
    } else {
        const quick = page.getByRole('button', { name: 'Continue', exact: true });
        const request = posted();
        await quick.press('Enter');
        const body = (await request).postDataJSON();
        assert.equal(body.text ?? null, null);
        assert.equal(body.answer.toolCallId, quickReplyCall);
        assert.deepEqual(body.answer.choices, [0]);
        await quick.waitFor({ state: 'hidden' });
    }
}

async function checkMessageReply(page, width, theme) {
    const field = page.getByRole('textbox', { name: 'Message to Sample bot', exact: true });
    const remove = page.getByRole('button', { name: 'Remove quote', exact: true });
    const reply = page.getByRole('menuitem', { name: 'Reply', exact: true });

    // Adding or removing a quote resizes the composer and moves the messages without arranging them again, so in a
    // browser their accessible boxes stay where they were (see "Where a node stands" in 18-native-client.md) and a
    // press at a box can miss its message. Opening a message's menu makes its icons, which builds that tree again
    // from the layout as it is, so the menu is opened and closed from the keyboard before a pointer is aimed.
    async function placeBoxes(message, name) {
        await focusWhenSettled(page, message, name);
        await page.keyboard.press('Shift+F10');
        await reply.waitFor({ state: 'attached', timeout: 10000 });
        await page.keyboard.press('Escape');
        await reply.waitFor({ state: 'detached' });
    }

    for (const [index, source] of replySources.entries()) {
        const author = source.role === 'user' ? 'You' : 'Sample bot';
        const name = source.role === 'user' ? 'You said' : 'Sample bot said';
        const message = page.getByRole('group', { name, exact: true }).filter({ hasText: source.parts[0].text });
        const text = message.getByText(source.parts[0].text, { exact: true });
        await focusWhenSettled(page, message, name);
        await page.keyboard.press('Shift+F10');
        await reply.waitFor({ state: 'attached', timeout: 10000 }).catch(async error => {
            await page.screenshot({ path: path.join(pictures, `reply-menu-failed-${index}-${width}-${theme}.png`) });
            const state = await page.evaluate(() => ({
                focus: document.activeElement?.outerHTML,
                menu: [...document.querySelectorAll('[role="menuitem"]')].map(item => item.getAttribute('aria-label') ?? item.textContent),
            }));
            throw new Error(`Shift+F10 did not offer Reply: ${JSON.stringify(state)}`, { cause: error });
        });
        await reply.press('Enter');
        await remove.waitFor({ state: 'attached' });
        await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Message to Sample bot');
        await page.screenshot({ path: path.join(pictures, `reply-draft-${index}-${width}-${theme}.png`) });
        await focusWhenSettled(page, field, 'Message to Sample bot');
        await page.keyboard.press('Escape');
        await remove.waitFor({ state: 'detached' });

        await placeBoxes(message, name);
        const bounds = await showOnCanvas(page, text);
        const x = bounds.x + bounds.width / 2;
        const y = bounds.y + bounds.height / 2;
        const cdp = await page.context().newCDPSession(page);
        await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] });
        await page.waitForTimeout(900);
        await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
        await cdp.detach();
        await reply.waitFor({ state: 'attached', timeout: 10000 });
        await reply.press('Enter');
        await remove.waitFor({ state: 'attached' });

        // The touch hold can leave selected text, and right-clicking a selection keeps the platform's text menu. A
        // fresh page clears it without a press on the message, which would show its actions and move it again.
        await page.reload();
        await page.locator('.uno-loader').waitFor({ state: 'hidden', timeout: 60000 });
        await placeBoxes(message, name);
        const copy = message.getByRole('button', { name: source.role === 'user' ? 'Copy message' : 'Copy reply', exact: true });
        const [wordsBox, copyBox] = await Promise.all([settledCanvasBounds(page, text), settledCanvasBounds(page, copy)]);
        assert(copyBox.y >= wordsBox.y + wordsBox.height - 1,
            `Short messages keep actions below their words. ${JSON.stringify({ wordsBox, copyBox })}`);
        assert(copyBox.width >= 32 && copyBox.height >= 32, 'The small copy mark keeps its pointer target.');
        const visible = await showOnCanvas(page, text);
        await page.mouse.click(visible.x + visible.width / 2, visible.y + visible.height / 2, { button: 'right' });
        await reply.waitFor({ state: 'attached' }).catch(async error => {
            await page.screenshot({ path: path.join(pictures, `reply-right-click-failed-${index}-${width}-${theme}.png`) });
            const ancestors = await text.evaluate(element => {
                const parents = [];
                for (let node = element; node; node = node.parentElement) {
                    const bounds = node.getBoundingClientRect();
                    parents.push({
                        id: node.id,
                        type: node.getAttribute('elementtype'),
                        style: node.getAttribute('style'),
                        top: bounds.top,
                        height: bounds.height,
                        scrollTop: node.scrollTop,
                        scrollHeight: node.scrollHeight,
                    });
                }
                return { focus: document.activeElement?.outerHTML, parents };
            });
            throw new Error(`Right-click did not offer Reply: ${JSON.stringify({
                pressed: visible, current: await text.boundingBox(), ancestors,
            })}`, { cause: error });
        });
        await reply.press('Enter');
        await remove.waitFor({ state: 'attached' });
        const words = `Sample reply ${index + 1}`;
        await focusWhenSettled(page, field, 'Message to Sample bot');
        await field.fill(words);
        assert.equal(await field.inputValue(), words);
        const posted = page.waitForRequest(request => request.method() === 'POST'
            && new URL(request.url()).pathname === `/api/spaces/${spaceId}/threads/${thread.id}/messages`);
        await page.getByRole('button', { name: 'Send', exact: true }).press('Enter');
        const sent = (await posted).postDataJSON();
        assert.equal(sent.text, words);
        assert.deepEqual(sent.quote, { threadId: thread.id, messageId: source.id });
        await remove.waitFor({ state: 'detached' });
        const sentReply = page.getByText(words, { exact: true }).locator('xpath=ancestor::*[@elementtype="ChatEntry"][1]');
        const quoteName = author === 'You' ? 'your' : `${author}'s`;
        const quote = sentReply.getByRole('button', { name: `Show ${quoteName} message: ${source.parts[0].text}`, exact: true });
        await quote.waitFor({ state: 'attached' });
        await page.screenshot({ path: path.join(pictures, `reply-sent-${index}-${width}-${theme}.png`) });
        await focusWhenSettled(page, quote, 'The sent reply quote');
        await page.keyboard.press('Enter');
        await page.waitForFunction(id => document.activeElement?.id === id, await message.getAttribute('id'))
            .catch(async error => {
                await page.screenshot({ path: path.join(pictures, `reply-source-failed-${index}-${width}-${theme}.png`) });
                const state = await page.evaluate(() => ({
                    focus: document.activeElement?.outerHTML,
                    messages: [...document.querySelectorAll('[elementtype="ChatEntry"]')]
                        .map(message => ({ id: message.id, name: message.getAttribute('aria-label') })),
                }));
                throw new Error(`The quote did not focus its source: ${JSON.stringify(state)}`, { cause: error });
            });
        const landed = await message.boundingBox();
        assert(landed && landed.y >= 0 && landed.y + landed.height <= page.viewportSize().height);
        await page.reload();
        await page.locator('.uno-loader').waitFor({ state: 'hidden', timeout: 60000 });
        await quote.waitFor({ state: 'attached', timeout: 15000 });
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth), false);
    }

    const botReply = page.getByText(botReplyWithQuote.parts[1].text, { exact: true })
        .locator('xpath=ancestor::*[@elementtype="ChatEntry"][1]');
    const botQuote = botReply.getByRole('button', { name: "Show your message: Sample earlier question", exact: true });
    const botSource = page.getByRole('group', { name: 'You said', exact: true })
        .filter({ hasText: replySources[0].parts[0].text });
    await focusWhenSettled(page, botQuote, 'The quote above the bot reply');
    await page.keyboard.press('Enter');
    await page.waitForFunction(id => document.activeElement?.id === id, await botSource.getAttribute('id'));
    await page.screenshot({ path: path.join(pictures, `bot-quoted-reply-${width}-${theme}.png`) });
}

async function checkCardAnswerQuote(page, width) {
    const quickTitle = page.getByText('Next', { exact: true });
    const quickAnswer = page.getByText('Continue', { exact: true });
    const pickerTitle = pickerCard.title;
    const pickerQuote = page.getByRole('button', { name: `Show the question: ${pickerTitle}`, exact: true });
    const pickerAnswer = page.getByRole('group', { name: `Answer to ${pickerTitle}. You said`, exact: true })
        .getByText('Returns', { exact: true });

    await quickTitle.waitFor({ state: 'attached', timeout: 10000 });
    await quickAnswer.waitFor({ state: 'attached', timeout: 10000 });
    await pickerQuote.waitFor({ state: 'attached', timeout: 10000 });
    await pickerAnswer.waitFor({ state: 'attached', timeout: 10000 });
    assert.equal(await page.getByRole('button', { name: 'Show the question: Next', exact: true }).count(), 0,
        'A quick-replies quote is plain text after the card is gone.');

    for (const [title, answer] of [[quickTitle, quickAnswer], [pickerQuote, pickerAnswer]]) {
        const titleBox = await title.boundingBox();
        const answerBox = await answer.boundingBox();
        assert(titleBox && answerBox, 'The quote and its answer must both have bounds.');
        assert(titleBox.y + titleBox.height <= answerBox.y + 1, 'The question must stand above the answer bubble.');
        assert(titleBox.x >= 0 && titleBox.x + titleBox.width <= width + 1,
            'The quote must fit inside the conversation.');
        assert(answerBox.x >= 0 && answerBox.x + answerBox.width <= width + 1,
            'The answer must fit inside the conversation.');
    }

    await pickerQuote.press('Enter');
    await page.waitForFunction(() =>
        document.activeElement?.getAttribute('aria-label') === 'You chose Returns.',
    null, { timeout: 10000 }).catch(async error => {
        throw new Error(`The quote did not focus its answered card; focus is ${await page.evaluate(() =>
            document.activeElement?.getAttribute('aria-label') ?? document.activeElement?.tagName)}.`, { cause: error });
    });
    const cardTitle = page.getByRole('heading', { name: pickerTitle, exact: true });
    await cardTitle.waitFor({ state: 'attached', timeout: 10000 });
    await page.waitForFunction(title => {
        const heading = [...document.querySelectorAll('h1, h2, h3, h4, h5, h6, [role="heading"]')]
            .find(node => (node.getAttribute('aria-label') ?? node.textContent) === title);
        const bounds = heading?.getBoundingClientRect();
        return bounds && bounds.height > 0 && bounds.top >= 0 && bounds.bottom <= window.innerHeight;
    }, pickerTitle, { timeout: 10000 });
    const bounds = await cardTitle.boundingBox();
    assert(bounds && bounds.y >= 0 && bounds.y + bounds.height <= page.viewportSize().height,
        `Pressing the quote brings the picker card into view: ${JSON.stringify(bounds)}.`);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth), false,
        'Card-answer quotes must not make the conversation scroll sideways.');
}

async function checkCardFormScene(page, name, width, theme, holdRefusal) {
    const field = name => page.getByRole('textbox', { name, exact: true });
    const send = page.getByRole('button', { name: 'Send answer', exact: true });
    const room = page.getByRole('combobox', { name: 'Room', exact: true });
    const capture = state => page.screenshot({ path: path.join(pictures, `card-form-${state}-${width}-${theme}.png`) });
    const postedAnswer = async action => {
        const posted = page.waitForRequest(request => request.method() === 'POST'
            && new URL(request.url()).pathname === `/api/spaces/${spaceId}/threads/${thread.id}/messages`);
        await action();
        const answer = (await posted).postDataJSON().answer;
        assert.equal(answer.toolCallId, formCall);
        return answer;
    };

    if (name === 'conversation-form-long') {
        const values = {};
        for (const spec of longForm.fields) {
            const box = field(spec.label);
            await box.waitFor({ state: 'attached' });
            await focusWhenSettled(page, box, spec.label);
            await fillInto(page, box, spec.label);
            values[spec.name] = spec.label;
            const bounds = await box.boundingBox();
            assert(bounds && bounds.x >= 0 && bounds.x + bounds.width <= width + 1, `${spec.label} fits at ${width}px.`);
        }
        await capture('20-fields');
        const answer = await postedAnswer(() => page.keyboard.press('Enter'));
        assert.deepEqual(answer.values, values);
        await waitForShown(page, 'You sent this form.');
        await waitForShown(page, 'Field 20: Field 20');
        return;
    }

    if (name === 'conversation-form-read-only' || name === 'conversation-form-closed') {
        const closed = name === 'conversation-form-closed';
        await waitForShown(page, closed ? 'Closed. The conversation went on.' : 'Only the person who received this card can answer this.');
        await send.waitFor({ state: 'hidden' });
        await capture(closed ? 'closed' : 'read-only');
        return;
    }

    if (name === 'conversation-form-answered-by-someone-else') {
        await waitForShown(page, 'The person who received this card sent this form.');
        await waitForShown(page, 'Room: Outside');
        await send.waitFor({ state: 'hidden' });
        await capture('answered-by-someone-else');
        return;
    }

    const day = field('Day');
    const people = field('People');
    const remarks = field('Remarks (optional)');
    const other = field('Your answer');
    await waitForShown(page, 'Waiting for you');
    for (const control of [day, people, room, remarks, send]) {
        const bounds = await boxOf(page, control);
        assert(bounds.x >= 0 && bounds.x + bounds.width <= width + 1, `A form control extends past the ${width}px viewport.`);
    }
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
        'The form must not scroll the conversation sideways.');

    if (name === 'conversation-form') {
        await capture('waiting');
        await send.press('Enter');
        await waitForShown(page, 'Day is needed.');
        await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Day');
        await fillInto(page, day, '2026-02-31');
        await waitForShown(page, 'Day is a date such as 2026-12-31.');
        await fillInto(page, people, '9');
        await waitForShown(page, 'People is between 2 and 8.');
        await capture('invalid');
    }

    await fillInto(page, day, formValues.day);
    await fillInto(page, people, formValues.people);
    await other.waitFor({ state: 'hidden' });
    await room.press('Enter');
    const chooseOther = page.getByRole('option', { name: 'Something else', exact: true });
    await chooseOther.waitFor({ state: 'attached', timeout: 10000 });
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    await page.keyboard.press('End');
    await chooseOther.press('Enter');
    await room.and(page.getByRole('combobox', { expanded: false })).waitFor({ state: 'attached' });
    await other.waitFor({ state: 'visible' });
    await fillInto(page, other, formValues.room);
    if (name === 'conversation-form') {
        await capture('alternative');
        let releaseRefusal;
        holdRefusal(new Promise(resolve => { releaseRefusal = resolve; }));
        try {
            const answer = await postedAnswer(() => send.press('Enter'));
            assert.deepEqual(answer.values, formValues);
            await waitForShown(page, 'Sending your answer.');
            await capture('sending');
        } finally {
            releaseRefusal();
        }
        await waitForShown(page,
            'DroverHand could not send your answer. The server could not answer. Try again. If it keeps happening, check the server log.');
        assert.equal(await other.inputValue(), formValues.room, 'The form keeps the draft after a failed send.');
        await capture('failed');
    }

    const retry = page.getByRole('button', { name: 'Try again', exact: true });
    if (name !== 'conversation-form') {
        await focusWhenSettled(page, remarks, 'Remarks (optional)');
    }
    const answer = await postedAnswer(() => name === 'conversation-form' ? retry.press('Enter') : page.keyboard.press('Enter'));
    assert.deepEqual(answer.values, formValues);
    assert.deepEqual(answer.otherFields, ['room']);
    await waitForShown(page, 'You sent this form.');
    await waitForShown(page, 'Room: Outside');
    if (name === 'conversation-form-answered-elsewhere') {
        await waitForShown(page, 'Answered on another device.');
        await capture('answered-elsewhere');
    } else {
        await capture('answered');
    }
}

async function checkCardDisplay(page, name, width, theme) {
    if (name === 'conversation-table') {
        const sort = page.getByRole('button', { name: 'Sort by Total', exact: true });
        const totals = page.locator('[aria-label^="Total: "]');
        await page.getByLabel('Total: 1000', { exact: true }).waitFor({ state: 'attached' });
        assert.ok(await totals.count() <= 24, 'Only the current table page is drawn.');
        await sort.press('Enter');
        await sort.getByText('Sorted up', { exact: true }).waitFor({ state: 'attached' });
        assert.equal(await totals.first().getAttribute('aria-label'), 'Total: 1');
        await sort.press('Enter');
        await sort.getByText('Sorted down', { exact: true }).waitFor({ state: 'attached' });
        assert.equal(await totals.first().getAttribute('aria-label'), 'Total: 1000');
        await sort.press('Enter');
        await sort.getByText('Sorted down', { exact: true }).waitFor({ state: 'detached' });
        await page.getByRole('button', { name: 'More rows', exact: true }).press('Enter');
        await page.getByLabel('Total: 988', { exact: true }).waitFor({ state: 'attached' });
        assert.equal(await page.getByLabel('Total: 1000', { exact: true }).count(), 0);
        assert.ok(await totals.count() <= 24);
    } else if (name === 'conversation-checklist') {
        await waitForShown(page, 'Checklist item 1');
        for (const [index, state] of ['Done', 'Doing', 'Failed', 'To do'].entries()) {
            await page.getByRole('group', { name: `Checklist item ${index + 1}, ${state}`, exact: true })
                .getByText(state, { exact: true }).waitFor({ state: 'attached' });
        }
        await page.getByRole('button', { name: 'More items', exact: true }).press('Enter');
        await waitForShown(page, 'Checklist item 25');
        assert.equal(await page.getByText('Checklist item 1', { exact: true }).count(), 0);
    } else if (name === 'conversation-board') {
        await page.getByRole('group', { name: 'Late parcels: 4, Needs attention', exact: true })
            .getByText('Needs attention', { exact: true }).waitFor({ state: 'attached' });
        await waitForShown(page, 'Sample international shipping backlog');
        await waitForShown(page, 'Sample warehouse inventory count');
        await waitForShown(page, 'Failed');
        await page.getByRole('link', { name: 'Top product, shop.example', exact: true }).waitFor({ state: 'attached' });
        await waitForShown(page, '(shop.example)');
    } else {
        await waitForShown(page, 'Read this fallback.');
        await waitForShown(page, 'This version of DroverHand cannot show this card. Answer by writing a message.');
        assert.equal(await page.getByRole('button', { name: 'Send answer', exact: true }).count(), 0);
    }

    await page.screenshot({ path: path.join(pictures, `card-display-${name}-${width}-${theme}.png`) });
}

// Type with key events once the input owns focus. Text with spaces goes through fillInto.
async function typeInto(page, box, words) {
    assert(!words.includes(' '), 'Words with a space are put in with fillInto.');
    await focusWhenSettled(page, box, 'Model search');
    await box.press('ControlOrMeta+A');
    await box.pressSequentially(words);
    await page.waitForFunction(({ label, value }) => [...document.querySelectorAll('input')].some(input => input.getAttribute('aria-label') === label && input.value === value),
        { label: await box.getAttribute('aria-label'), value: words }, { timeout: 5000 });
}

// Puts words in a box in place of what it holds, as the platform's input does and without keys. The app puts back what a
// box held when the words came before the box was the one in focus, so they are put in again until the box keeps them.
async function fillInto(page, box, words) {
    for (let attempt = 0; attempt < 8; attempt++) {
        await box.focus();
        await page.waitForTimeout(150);
        await box.fill(words);
        await page.waitForTimeout(150);
        if (await box.inputValue() === words) {
            return;
        }
    }
    assert.equal(await box.inputValue(), words, 'The words were put in the box.');
}

// What the semantic tree says about an element, as one line, so a state the app marks can be asked for by its words.
async function attributesOf(locator) {
    return await locator.first().evaluate(element => [...element.attributes].map(attribute => `${attribute.name}=${attribute.value}`).join(' '));
}

// Wait for the browser tree to report the control's layout.
async function boxOf(page, locator, hasLayout = () => true) {
    for (let tries = 0; tries < 50; tries++) {
        const box = await locator.boundingBox();
        if (box && hasLayout(box)) {
            return box;
        }
        await page.waitForTimeout(100);
    }
    throw new Error(`The control did not reach the expected layout: ${locator}.`);
}

// A chip of the phone's row can be off to the side: the row is scrolled sideways, with the wheel, until the chip is whole.
async function revealSideways(page, target, row) {
    const width = page.viewportSize().width;
    for (let tries = 0; tries < 30; tries++) {
        const box = await boxOf(page, target);
        if (box.x >= 0 && box.x + box.width <= width) {
            return;
        }
        // The pointer goes over the middle of the window at the row's height: the row's own first chip may be scrolled out.
        const over = await boxOf(page, row);
        await page.mouse.move(width / 2, over.y + over.height / 2);
        await page.mouse.wheel(0, box.x < 0 ? -160 : 160);
        await page.waitForTimeout(150);
    }
    throw new Error('The chip could not be scrolled into view.');
}

async function focusedName(page) {
    return await page.evaluate(() => document.activeElement?.getAttribute('aria-label') ?? '');
}

// the effort and the web search used to be four controls.
async function checkBotEditorModelPicker(page, width, theme, fixture) {
    const search = page.getByRole('textbox', { name: 'Search models', exact: true });
    const pointer = async target => {
        await target.waitFor({ state: 'visible', timeout: 10000 });
        const box = await showOnCanvas(page, target);
        await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
    };
    // The trigger is the first line of the section, and the page's tree keeps the place it had before the section opened,
    // so it is opened with the keyboard, which is also how it is reached without a pointer.
    const open = async target => {
        await target.waitFor({ state: 'visible', timeout: 10000 });
        await target.press('Enter');
    };
    const capture = name => page.screenshot({ path: path.join(pictures, `${name}-${width}-${theme}.png`) });
    const openSection = async () => {
        await page.getByRole('textbox', { name: 'Instructions', exact: true }).waitFor({ state: 'attached', timeout: 15000 });
        await clickOnCanvas(page, page.getByRole('button', { name: /^Model(?:,|$)/, expanded: false }));
        await page.getByRole('button', { name: /^Model(?:,|$)/, expanded: true }).waitFor({ state: 'attached' });
    };
    const trigger = name => page.getByRole('button', { name, exact: true });
    const reload = async () => {
        await page.goto(`${origin}/bots/${botId}`);
        await page.locator('.uno-loader').waitFor({ state: 'hidden', timeout: 60000 });
        await openSection();
        // The editor reads the bot's models after it opens, and the trigger is the picker's once they are read.
        await shown(page, 'Loading the models of this connection.').waitFor({ state: 'detached', timeout: 20000 });
    };

    // A space with no model to offer: the picker says so, and its one action goes to the model connections.
    fixture.mode('empty');
    await reload();
    // With no model offered the trigger can only name the bot's model by its id.
    await open(trigger(/^Model: sample-model/));
    await page.getByText('No model can answer yet.', { exact: true }).first().waitFor({ state: 'attached', timeout: 10000 });
    // The section has a link of its own to the same place, so the picker's is the one in its popup.
    await page.getByRole('dialog', { name: 'Popup' }).getByRole('link', { name: 'Manage model connections', exact: true }).waitFor({ state: 'visible' });
    await capture('bot-editor-model-picker-empty');
    await page.keyboard.press('Escape');
    await search.waitFor({ state: 'hidden', timeout: 10000 });

    fixture.mode('normal');
    await reload();
    for (const old of ['Connection', 'Reasoning effort', 'Web search']) {
        assert.equal(await page.getByLabel(old, { exact: true }).count(), 0, `The ${old} control is replaced by the Model trigger.`);
    }
    const first = trigger('Model: Sample default, Sample connection');
    await first.waitFor({ state: 'visible', timeout: 10000 });
    assert.equal(await page.getByRole('button', { name: /^Model: / }).count(), 1, 'The Model section has one trigger.');
    await capture('bot-editor-model-picker');

    await open(first);
    await search.waitFor({ state: 'visible', timeout: 10000 });
    assert.equal(await page.getByRole('button', { name: /^Use the bot's default/ }).count(), 0, 'The bot editor has no default row to fall back to.');
    await typeInto(page, search, 'large');
    await page.getByRole('button', { name: `Sample large model, ${thirdConnectionName}`, exact: true }).waitFor({ state: 'visible' });
    await capture('bot-editor-model-picker-open');
    await pointer(page.getByRole('radio', { name: 'High', exact: true }).first());
    await search.waitFor({ state: 'hidden', timeout: 10000 });
    await trigger(`Model: Sample large model · High, ${thirdConnectionName}`).waitFor({ state: 'visible', timeout: 10000 });
    await capture('bot-editor-model-picker-chosen');

    const savesBefore = fixture.saves().length;
    await pointer(page.getByRole('button', { name: /^Save changes/ }));
    const deadline = Date.now() + 10000;
    while (fixture.saves().length === savesBefore && Date.now() < deadline) {
        await page.waitForTimeout(100);
    }
    const saved = fixture.saves().at(-1);
    assert.equal(saved?.modelConnectionId, largeConnectionId, 'The draft holds the connection of the chosen model.');
    assert.equal(saved?.model, 'shared-model', 'The draft holds the chosen model.');
    assert.equal(saved?.modelSettings?.reasoningEffort, 'high', 'The draft holds the chosen effort.');

    // The next screen is reached by history, which a dirty editor answers with a prompt, so the scene ends once the save
    // is read back and the bar of unsaved changes has gone.
    await page.getByRole('button', { name: /^(?:Save changes|Saving)/ }).waitFor({ state: 'hidden', timeout: 15000 });
}

async function checkConversationSearch(page, width) {
    if (width === 360) {
        // A phone shows the crew before the conversation. Open that screen as a person would on a fresh tab.
        await page.goto(`${origin}/`);
        await page.locator('.uno-loader').waitFor({ state: 'hidden', timeout: 60000 });
    } else {
        await page.evaluate(url => { history.pushState(null, '', url); dispatchEvent(new PopStateEvent('popstate')); }, `/talk/${botId}`);
    }

    const searchBox = page.getByRole('textbox', { name: 'Search conversations', exact: true });
    await searchBox.waitFor({ state: 'visible', timeout: 15000 });

    const topMessageWords = 'The lighthouse keeper visits on Tuesdays.';
    const topMessage = page.getByText(topMessageWords, { exact: true }).first();
    const waitForMessagePosition = (top, bottom) => page.waitForFunction(({ words, top, bottom }) => {
        const message = [...document.querySelectorAll('[data-uno-standalone-text="true"]')]
            .find(node => node.textContent === words);
        const group = message?.closest('[role="group"]');
        if (!group) { return false; }
        const box = group.getBoundingClientRect();
        return box.height > 0 && (top === null || box.top >= top) && box.bottom <= bottom;
    }, { words: topMessageWords, top, bottom }, { timeout: 10000 });

    if (width === 1280) {
        await page.getByText('The lighthouse lamp was polished today.', { exact: true }).first().waitFor({ state: 'attached', timeout: 15000 });
        await topMessage.waitFor({ state: 'attached', timeout: 15000 });
        await waitForMessagePosition(null, 120);
    }

    // The exact request and the heading the app builds from the words it searched for prove the query landed.
    await typeSearch(page, searchBox, 'zebra');
    const nothing = page.getByRole('heading', { name: 'Nothing matches “zebra”', exact: true });
    await nothing.waitFor({ state: 'attached', timeout: 10000 });
    // Exercise the drawn button at its accessible position after the explanation wraps.
    await clickOnCanvas(page, page.getByRole('button', { name: 'Clear the search', exact: true }).last());
    await nothing.waitFor({ state: 'detached', timeout: 10000 });

    await typeSearch(page, searchBox, 'lighthouse');
    await page.locator('[aria-label="2 messages found."]')
        .or(page.getByText('2 messages found.', { exact: true }))
        // The count is both announced and drawn, so either or both can be present at once.
        .first()
        .waitFor({ state: 'attached', timeout: 10000 });

    const firstHit = page.getByRole('link', { name: /The lighthouse keeper visits on Tuesdays\./ });
    const secondHit = page.getByRole('link', { name: /The lighthouse lamp was polished today\./ });
    await firstHit.waitFor({ state: 'attached', timeout: 10000 });
    await secondHit.waitFor({ state: 'attached', timeout: 10000 });

    await firstHit.focus();
    await page.keyboard.press('ArrowDown');
    await page.waitForFunction(() =>
        (document.activeElement?.getAttribute('aria-label') ?? '').includes('The lighthouse lamp was polished today.'),
    null, { timeout: 5000 });
    await page.keyboard.press('ArrowUp');
    await page.waitForFunction(() =>
        (document.activeElement?.getAttribute('aria-label') ?? '').includes('The lighthouse keeper visits on Tuesdays.'),
    null, { timeout: 5000 });

    await firstHit.dispatchEvent('click');
    await page.waitForURL(url => url.pathname.endsWith(`/talk/${botId}`) && url.hash === `#message-${searchTopMessageId}`, { timeout: 15000 });
    await topMessage.waitFor({ state: 'attached', timeout: 15000 });
    await waitForMessagePosition(80, 900);
    process.stdout.write(`conversation-search ${width}: passed\n`);
    progress(`conversation-search ${width}`);
}

async function checkSharedApproval(page, width, theme) {
    const answers = label => page.getByRole('button', { name: label, exact: true });
    await answers('Approve').nth(2).waitFor({ state: 'visible', timeout: 60000 });
    await checkCardFits(page, width, [answers('Approve').first(), answers('Deny').first()]);
    await page.screenshot({ path: path.join(pictures, `conversation-approval-waiting-${width}-${theme}.png`) });

    for (const [index, label, key] of [[0, 'Approve', 'Enter'], [1, 'Deny', 'Space']]) {
        const answer = answers(label).first();
        await focusWhenSettled(page, answer, label);
        const sent = page.waitForResponse(response => response.request().method() === 'POST'
            && new URL(response.url()).pathname.endsWith(`/tool-calls/${approvalCallIds[index]}/decision`));
        await page.keyboard.press(key);
        assert((await sent).ok(), `${label} sends a decision for the named call.`);
        await answers(label).nth(2 - index).waitFor({ state: 'detached' });
    }

    assert.deepEqual(approvalDecisions, [
        { toolCallId: approvalCallIds[0], approved: true },
        { toolCallId: approvalCallIds[1], approved: false },
    ]);
}

async function checkSharedCard(page, name, width, theme) {
    const capture = state => page.screenshot({ path: path.join(pictures, `${name}-${state}-${width}-${theme}.png`) });
    const button = label => page.getByRole('button', { name: label, exact: true });
    if (name === 'conversation-takeover') {
        const open = button('Open the screen');
        const decline = button('I cannot do it');
        await page.getByRole('heading', { name: 'Sample bot asks you to take over its screen', exact: true })
            .waitFor({ state: 'visible' });
        await checkCardFits(page, width, [open, decline]);
        await capture('waiting');
        await focusWhenSettled(page, decline, 'I cannot do it');
        await page.keyboard.press('Enter');
        await button('Back').waitFor({ state: 'visible' });
        await focusWhenSettled(page, button('Back'), 'Back');
        await page.keyboard.press('Space');
        await open.waitFor({ state: 'visible' });
    } else if (name === 'conversation-file-card') {
        const picture = button(`View ${cardPicture.caption}`);
        const expand = button(`Show all of ${cardText.name}`);
        const download = page.getByRole('link', { name: `Download ${sampleAudio.name}`, exact: true });
        const play = button(`Play ${sampleAudio.name}`);
        await page.getByRole('img', { name: cardPicture.caption, exact: true }).waitFor({ state: 'attached' });
        await page.getByText(cardPicture.caption, { exact: true }).waitFor({ state: 'attached' });
        await page.getByText(cardText.caption, { exact: true }).waitFor({ state: 'attached' });
        await checkCardFits(page, width, [picture, expand, download, play]);
        for (const file of [cardPicture, cardText, sampleAudio]) {
            assert.equal(await page.getByRole('heading', { name: file.name, exact: true }).count(), 0,
                'The file name is not a heading.');
        }
        await capture('ready');

        await focusWhenSettled(page, picture, cardPicture.caption);
        await page.keyboard.press('Enter');
        const pictureDownload = button(`Download ${cardPicture.name}`);
        await pictureDownload.waitFor({ state: 'attached' });
        await page.keyboard.press('Escape');
        await pictureDownload.waitFor({ state: 'detached' });

        await focusWhenSettled(page, expand, 'Show all');
        const read = page.waitForResponse(response => response.ok()
            && response.request().method() === 'GET'
            && new URL(response.url()).pathname.endsWith(`/files/${cardText.id}`));
        await page.keyboard.press('Enter');
        assert((await read).ok());
        await expand.waitFor({ state: 'detached' });
        await page.getByLabel(`All of ${cardText.name}`, { exact: true }).waitFor({ state: 'attached' });

        await focusWhenSettled(page, download, `Download ${sampleAudio.name}`);
        const saving = page.waitForEvent('download');
        await page.keyboard.press('Enter');
        const saved = await saving;
        assert.equal(saved.suggestedFilename(), sampleAudio.name);
        assert.deepEqual(await fs.readFile(await saved.path()), sampleAudioBytes);
        await checkMediaDialog(page, width, theme);
    } else {
        const label = `Sample bot asked Sample helper: ${handoffTask}`;
        const closed = page.getByRole('button', { name: label, exact: true, expanded: false });
        await checkCardFits(page, width, [closed]);
        await capture('closed');
        await focusWhenSettled(page, closed, 'Handed work');
        await page.keyboard.press('Enter');
        await waitForShown(page, 'The sample folder contains the report.');
        const opened = page.getByRole('button', { name: label, exact: true, expanded: true });
        await checkCardFits(page, width, [opened]);
        await capture('open');
        await focusWhenSettled(page, opened, 'Handed work');
        await page.keyboard.press('Space');
        await closed.waitFor({ state: 'visible' });
    }
}

async function checkCardFits(page, width, controls) {
    for (const control of controls) {
        await control.waitFor({ state: 'visible' });
        assert(await control.isEnabled(), 'The visible card action is enabled.');
        const box = await showOnCanvas(page, control, 0);
        assert(box.width > 0 && box.x >= -1 && box.x + box.width <= width + 1,
            `Card control exceeds the ${width}px viewport: ${JSON.stringify(box)}.`);
    }
}

async function checkAppearance(page, width, theme) {
    const account = page.getByRole('button', { name: /^(Settings for )?Sample person$/ });
    // The dock already has a way home. A second bar used to take a whole row above every work screen.
    const home = page.getByRole('button', { name: 'DroverHand', exact: true });
    const title = page.getByRole('heading', { name: 'Crew', exact: true });
    if (width === 1280) {
        await checkPhoneNavLayout(page, width);
        await page.setViewportSize({ width: 720, height: 1000 });
        await home.waitFor({ state: 'hidden' });
        await page.getByRole('link', { name: 'Chats', exact: true }).waitFor({ state: 'visible' });
        await checkPhoneNavLayout(page, 720);
        await page.setViewportSize({ width: 720, height: 420 });
    }
    await checkPhoneNavLayout(page, page.viewportSize().width);
    await home.waitFor({ state: 'hidden', timeout: 5000 });
    await focusSettled(page);
    const titleBox = await title.boundingBox();
    assert(titleBox && titleBox.y >= 0 && titleBox.y < 44,
        `The work title starts in the first row above the dock: ${JSON.stringify(titleBox)}`);
    if (width === 1280) {
        await page.setViewportSize({ width, height: 1000 });
        await checkPhoneNavLayout(page, width);
    }
    const connections = page.getByRole('button', { name: 'Connections', exact: true });
    await connections.focus();
    await page.keyboard.press('Enter');
    for (const name of ['Models and voice', 'Tools and services']) {
        await page.getByRole('heading', { name, exact: true }).waitFor({ state: 'attached', timeout: 5000 });
    }
    for (const name of ['Models', 'Tools', 'Extensions']) {
        await page.getByRole('menuitem', { name, exact: true }).waitFor({ state: 'visible', timeout: 5000 });
    }
    assert.equal(await page.getByRole('menuitem', { name: 'Sign out', exact: true }).count(), 0);
    const destination = name => page.getByRole('menuitem', { name, exact: true });
    const connectionSearch = page.getByRole('textbox', { name: 'Find a connection', exact: true });
    await settledCanvasBounds(page, destination('Tools'));
    await page.screenshot({ path: path.join(pictures, `connections-${width}-${theme}.png`) });
    await clickOnCanvas(page, connectionSearch);
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Find a connection', null, { timeout: 5000 });
    // Measure the same active editor in both cases, after Uno has replaced its empty input with a text value.
    await connectionSearch.fill('connections');
    await destination('Tools').waitFor({ state: 'visible' });
    await destination('Models').waitFor({ state: 'visible' });
    const beforeFilter = await settledCanvasBounds(page, connectionSearch);
    await connectionSearch.fill('unmatched sample');
    await waitForShown(page, 'No matching connections.');
    await connectionSearch.fill('live avatar');
    await destination('Voice').waitFor({ state: 'visible' });
    assert.equal(await page.getByRole('menuitem').count(), 1);
    const afterFilter = await settledCanvasBounds(page, connectionSearch);
    assert(Math.abs(beforeFilter.y - afterFilter.y) < 1, `Search stays in place as connections are filtered. ${JSON.stringify({ beforeFilter, afterFilter })}`);
    await connectionSearch.fill('phone');
    await destination('Tools').waitFor({ state: 'visible' });
    await focusWhenSettled(page, connectionSearch, 'Find a connection');
    await page.keyboard.press('ArrowDown');
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Tools', null, { timeout: 5000 });
    await page.keyboard.press('Escape');
    await page.getByRole('textbox', { name: 'Find a connection' }).waitFor({ state: 'detached' });
    await account.dispatchEvent('click');
    const search = page.getByRole('textbox', { name: 'Find a setting', exact: true });
    await search.waitFor({ state: 'attached' });
    await page.getByRole('heading', { name: 'Preferences', exact: true }).waitFor({ state: 'attached' });
    await settledCanvasBounds(page, destination('Appearance'));
    await page.screenshot({ path: path.join(pictures, `settings-${width}-${theme}.png`) });
    assert.equal(await destination('Tools').count(), 0);
    await waitForShown(page, 'Daybreak');
    await search.fill('unmatched sample');
    await waitForShown(page, 'No matching settings.');
    await search.fill('connections');
    await page.getByRole('menuitem', { name: 'Models', exact: true }).waitFor({ state: 'visible' });
    await page.getByRole('menuitem', { name: 'Tools', exact: true }).waitFor({ state: 'visible' });
    await page.getByRole('menuitem', { name: 'Appearance', exact: true }).waitFor({ state: 'detached' });
    await search.fill('chat width');
    await destination('Appearance').waitFor({ state: 'visible' });
    assert.equal(await page.getByRole('menuitem').count(), 1);
    await search.fill('appear');
    await page.getByRole('menuitem', { name: 'Sign out', exact: true }).waitFor({ state: 'detached' });
    await clickOnCanvas(page, destination('Appearance'));
    // The device fields can be attached before the theme choices finish loading.
    await page.getByRole('heading', { name: 'Theme', exact: true }).waitFor({ state: 'attached' });
    const selected = name => page.getByRole('radio', { name: new RegExp(`^${name}, in use`) });
    const option = name => page.getByRole('radio', { name: new RegExp(`^${name}[.]`) });
    await selected('Daybreak').waitFor({ state: 'visible' });
    await focusSettled(page);
    await page.screenshot({ path: path.join(pictures, `theme-list-${width}-${theme}.png`) });
    for (const name of ['Front Office', 'Night Yard', 'Signal Room', 'Paper Ledger', 'Workbench', 'Blueprint', 'Quiet Hours',
        'Foundry', 'Candy Circuit', 'Green Screen']) {
        const box = await settledCanvasBounds(page, option(name));
        assert(box && box.width > 0 && box.x >= 0 && box.x + box.width <= width + 1, `${name} fits at ${width}px`);
    }

    await clickOnCanvas(page, option('Night Yard'));
    await selected('Night Yard').waitFor({ state: 'visible' });
    await focusWhenSettled(page, selected('Night Yard'), 'Night Yard');
    await page.keyboard.press('End');
    await focusSettled(page);
    await page.keyboard.press('Space');
    await selected('Green Screen').waitFor({ state: 'visible' });
    await page.waitForFunction(() => JSON.parse(localStorage.getItem('drover.theme')).themeId === 'green-screen');
    const background = page.getByRole('combobox', { name: 'Background on this device', exact: true });
    // Changing a theme remakes the dialog and restores focus to the chosen theme first.
    await settledCanvasBounds(page, background);
    await focusSettled(page);
    await focusWhenSettled(page, background, 'Background on this device');
    await page.keyboard.press('Enter');
    await page.getByRole('option', { name: 'Grid with gentle motion', exact: true }).waitFor({ state: 'attached' });
    await focusSettled(page);
    await page.keyboard.press('End');
    await page.keyboard.press('Enter');
    await page.waitForFunction(() => localStorage.getItem('drover.workspace.background') === 'SoftGrid');
    await page.getByRole('option', { name: 'Grid with gentle motion', exact: true }).waitFor({ state: 'detached' });
    await focusSettled(page);
    await page.screenshot({ path: path.join(pictures, `background-${width}-${theme}.png`) });
    await page.keyboard.press('Escape');
    await background.waitFor({ state: 'detached', timeout: 5000 });
    const animated = width === 360 && theme === 'dark';
    if (animated) {
        await page.emulateMedia({ reducedMotion: 'no-preference' });
    }
    await page.reload();
    await page.getByRole('heading', { name: 'Crew', exact: true }).waitFor({ state: 'attached' });
    await page.waitForFunction(() => localStorage.getItem('drover.workspace.background') === 'SoftGrid'
        && JSON.parse(localStorage.getItem('drover.theme')).themeId === 'green-screen');
    await focusSettled(page);
    if (width === 360) {
        // Sample an empty patch of the yard well below the only bot. A frame in the fade must differ
        // from the initial one, while a reduced-motion background must keep exactly the same pixels.
        const patch = () => page.screenshot({ clip: { x: 48, y: 410, width: 220, height: 240 } });
        const first = await patch();
        await page.waitForTimeout(5400);
        const second = await patch();
        assert.equal(first.equals(second), !animated, 'Only a motion-enabled grid may fade.');
    }
    if (animated) {
        await page.emulateMedia({ reducedMotion: 'reduce' });
    }
}

async function checkChatPreferences(page, width, theme) {
    const field = page.getByRole('textbox', { name: 'Message to Sample bot', exact: true });
    await field.waitFor({ state: 'visible' });
    const before = await field.boundingBox();
    if (width === 360) {
        await page.getByRole('link', { name: 'Back to conversations', exact: true }).dispatchEvent('click');
    } else {
        await fillInto(page, field, 'Sample draft');
    }
    await page.getByRole('button', { name: /^(Settings for )?Sample person$/ }).dispatchEvent('click');
    await page.getByRole('menuitem', { name: 'Appearance', exact: true }).dispatchEvent('click');
    const heading = page.getByRole('heading', { name: 'Chat on this device', exact: true });
    await heading.waitFor({ state: 'attached', timeout: 8000 });
    await page.mouse.move(width / 2, 480);
    await page.mouse.wheel(0, 4200);
    await focusSettled(page);
    const select = label => page.getByRole('combobox', { name: label, exact: true });
    for (const label of ['Message layout', 'Chat width', 'Long replies', 'Send shortcut', 'While the bot works', 'Message timestamps']) {
        const box = await select(label).boundingBox();
        assert(box && box.width > 0 && box.x >= 0 && box.x + box.width <= width + 1, label);
    }
    await page.screenshot({ path: path.join(pictures, `chat-preferences-${width}-${theme}.png`) });

    const choose = async (label, option, key, value) => {
        await focusWhenSettled(page, select(label), label);
        await page.keyboard.press('Enter');
        const item = page.getByRole('option', { name: option, exact: true });
        await item.waitFor({ state: 'attached', timeout: 5000 });
        await focusSettled(page);
        await page.keyboard.press(key === 'send-shortcut' ? 'ArrowDown' : 'End');
        await page.keyboard.press('Enter');
        await page.waitForFunction(([key, value]) => localStorage.getItem(key) === value,
            [`drover.conversation.${key}`, value], { timeout: 5000 });
    };
    await choose('Message layout', 'Document', 'layout', 'Document');
    await choose('Chat width', 'Full width', 'width', 'Full');
    await choose('Long replies', 'Follow the latest words', 'reply-scroll', 'FollowLatest');
    await choose('While the bot works', 'Steer now (hold Steer to queue)', `busy-send.${person.userId}`, 'Steer');
    await choose('Send shortcut', 'Ctrl+Enter or Cmd+Enter', 'send-shortcut', 'ModifiedEnter');
    await page.keyboard.press('Escape');
    await heading.waitFor({ state: 'detached', timeout: 5000 });
    if (width === 360) {
        await page.goto(`${origin}/talk/${botId}`);
        await field.waitFor({ state: 'visible' });
        await fillInto(page, field, 'Sample draft');
    } else {
        assert.equal(await field.inputValue(), 'Sample draft');
        await field.waitFor({ state: 'visible' });
        assert((await field.boundingBox()).width > before.width, 'Full width expands the open composer.');
    }
    await focusWhenSettled(page, field, 'Message');
    await page.keyboard.press('End');
    await page.keyboard.press('Enter');
    await page.keyboard.type('Second line');
    assert.equal((await field.inputValue()).replace(/\r\n?/g, '\n'), 'Sample draft\nSecond line');
    const sent = page.waitForRequest(request => request.method() === 'POST'
        && new URL(request.url()).pathname.endsWith('/messages'), { timeout: 8000 });
    await page.keyboard.press(theme === 'light' ? 'Meta+Enter' : 'Control+Enter');
    assert.equal((await sent).postDataJSON().whenBusy, 'steer');
    assert.equal((await sent).postDataJSON().text.replace(/\r\n?/g, '\n'), 'Sample draft\nSecond line');
    const stop = page.getByRole('button', { name: 'Stop', exact: true });
    await stop.waitFor({ state: 'visible' });
    const beforeDraft = await boxOf(page, stop, box => box.width > 0);
    const queue = page.getByRole('button', { name: 'Queue', exact: true });
    await queue.waitFor({ state: 'hidden' });
    await fillInto(page, field, 'Sample follow-up');
    const send = page.getByRole('button', { name: 'Steer', exact: true });
    await send.waitFor({ state: 'visible' });
    const other = await boxOf(page, queue, box => box.width > 0);
    const preferred = await boxOf(page, send);
    assert(other.x >= 0 && other.x + other.width <= preferred.x && preferred.x + preferred.width <= beforeDraft.x,
        'Queue and Steer fit beside Stop without overlapping.');
    assert.equal((await boxOf(page, stop)).x, beforeDraft.x, 'Typing keeps Stop at the trailing edge.');
    await page.screenshot({ path: path.join(pictures, `busy-draft-${width}-${theme}.png`) });
    await focusSettled(page);
    const queued = page.waitForRequest(request => request.method() === 'POST'
        && new URL(request.url()).pathname.endsWith('/messages'), { timeout: 8000 });
    if (theme === 'dark') {
        await page.mouse.click(preferred.x + preferred.width / 2, preferred.y + preferred.height / 2, { delay: 750 });
    } else if (width === 360) {
        await page.mouse.click(other.x + other.width / 2, other.y + other.height / 2);
    } else {
        await focusWhenSettled(page, queue, 'Queue');
        await page.keyboard.press('Enter');
    }
    assert.equal((await queued).postDataJSON().whenBusy, 'queue');
    await queue.waitFor({ state: 'hidden' });
    const steer = page.getByRole('button', { name: 'Steer now', exact: true });
    await steer.waitFor({ state: 'attached', timeout: 8000 });
    await focusWhenSettled(page, steer, 'Steer now');
    await page.screenshot({ path: path.join(pictures, `queued-message-${width}-${theme}.png`) });
    await page.keyboard.press('Enter');
    await steer.waitFor({ state: 'detached', timeout: 8000 });
    await waitForShown(page, 'Sent. Sample bot reads it at its next step.');
    await page.evaluate(user => {
        for (const key of ['layout', 'width', 'reply-scroll', 'send-shortcut', `busy-send.${user}`]) {
            localStorage.removeItem(`drover.conversation.${key}`);
        }
    }, person.userId);
}

async function checkJumpToLatest(page, width, theme) {
    const field = page.getByRole('textbox', { name: 'Message to Sample bot', exact: true });
    const jump = page.getByRole('button', { name: 'Jump to latest', exact: true });
    const last = shown(page, approvalMessages[15].parts[0].text).first();
    await last.waitFor({ state: 'attached', timeout: 20000 });
    const port = last.locator('xpath=ancestor::*[contains(@class,"uno-semantic-scroll-port")][1]');
    const area = await boxOf(page, port, box => box.height > 0);
    assert.ok(area?.height > 0);
    await page.mouse.move(area.x + area.width / 2, area.y + area.height / 2);
    await page.mouse.wheel(0, -area.height);
    await jump.waitFor({ state: 'visible', timeout: 10000 });
    const box = await settledCanvasBounds(page, jump);
    assert.ok(box.width >= 32 && box.height >= 32 && box.x >= 0 && box.x + box.width <= width);
    const visible = await port.boundingBox();
    assert.ok(box.y >= visible.y + visible.height - 1, 'The jump button is below the message viewport.');
    assert.ok(box.y + box.height <= (await field.boundingBox()).y);
    await page.screenshot({ path: path.join(pictures, `jump-${width}-${theme}.png`) });
    await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
    await jump.waitFor({ state: 'hidden', timeout: 10000 });
    await page.waitForFunction(node => node === document.activeElement, await field.elementHandle(), { timeout: 10000 });
    const end = await last.boundingBox();
    assert.ok(end.y >= area.y && end.y + end.height <= area.y + area.height + 1);

    await page.mouse.move(area.x + area.width / 2, area.y + area.height / 2);
    await page.mouse.wheel(0, -area.height);
    await jump.waitFor({ state: 'visible', timeout: 10000 });
    await jump.focus();
    await page.keyboard.press('End');
    await jump.waitFor({ state: 'hidden', timeout: 10000 });
    await page.waitForFunction(node => node === document.activeElement, await field.elementHandle(), { timeout: 10000 });
    const returned = await last.boundingBox();
    assert.ok(returned.y >= area.y && returned.y + returned.height <= area.y + area.height + 1);
}

// Approving one of several waiting requests must leave the reader where they were and the focus near the answered
// card, not on a control in the composer. The mock holds a conversation longer than the viewport with three calls
// waiting: the first is answered with the pointer, the second from the keyboard, and one is left waiting below.
async function checkApprovalKeepsPosition(page, width, theme) {
    const approves = page.getByRole('button', { name: 'Approve', exact: true });
    await approves.nth(2).waitFor({ state: 'attached', timeout: 20000 });
    const click = async button => {
        let bounds = await button.boundingBox();
        assert.ok(bounds, 'The approval button has pointer bounds.');
        for (let attempt = 0; attempt < 10; attempt++) {
            await page.waitForTimeout(100);
            const next = await button.boundingBox().catch(() => null);
            if (next && Math.abs(next.x - bounds.x) < 0.5 && Math.abs(next.y - bounds.y) < 0.5) {
                bounds = next;
                break;
            }

            bounds = next ?? bounds;
        }

        await page.screenshot({ path: path.join(pictures, `approval-before-pointer-${width}-${theme}.png`) });
        process.stdout.write(`approval pointer ${width} ${theme}: ${JSON.stringify(bounds)}\n`);
        await page.mouse.click(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2, { delay: 100 });
    };

    // Pointer input scrolls the canvas itself. Focusing its semantic DOM button first can scroll the browser's
    // accessibility layer independently, leaving its bounds out of step with the painted control.
    const scrollArea = await approves.first().evaluate(button => {
        const port = button.closest('.uno-semantic-scroll-port');
        const bounds = port?.getBoundingClientRect();
        return bounds ? { x: bounds.x, y: bounds.y, width: bounds.width, height: bounds.height } : null;
    });
    assert.ok(scrollArea?.width > 0 && scrollArea?.height > 0,
        `The conversation is laid out: ${JSON.stringify(scrollArea)}.`);
    const x = scrollArea.x + scrollArea.width / 2;
    const y = scrollArea.y + scrollArea.height / 2;
    await page.mouse.move(x, y);
    const buttonBox = () => approves.first().boundingBox().catch(() => null);
    const inside = box => box
        && box.y >= scrollArea.y - 1
        && box.y + box.height <= scrollArea.y + scrollArea.height + 1;
    const middle = scrollArea.y + scrollArea.height / 2;
    let firstButton = await buttonBox();
    for (let attempt = 0; attempt < 16; attempt++) {
        if (!firstButton) {
            await page.waitForTimeout(100);
            firstButton = await buttonBox();
            continue;
        }

        const distance = firstButton.y + firstButton.height / 2 - middle;
        if (Math.abs(distance) <= 20) {
            break;
        }

        await page.mouse.wheel(0, Math.max(-260, Math.min(260, distance)));
        await page.waitForTimeout(350);
        firstButton = await buttonBox();
    }
    assert.ok(inside(firstButton),
        `The first approval is inside the conversation: ${JSON.stringify({ firstButton, scrollArea })}.`);
    // Leave room below the current offset before a waiting card shrinks into its answered row. At the foot,
    // the new scroll range can clamp the old offset even when the reader's position is restored correctly.
    await page.mouse.wheel(0, -scrollArea.height / 6);
    await page.waitForTimeout(400);
    const anchor = await page.evaluate(() => {
        const inView = [...document.querySelectorAll('[role="group"]')].find(node => {
            const box = node.getBoundingClientRect();
            return box.height > 0 && box.top >= 0 && box.bottom <= window.innerHeight && !node.textContent?.includes('Approve');
        });
        if (!inView) { return null; }
        const box = inView.getBoundingClientRect();
        return { id: inView.id, top: box.top };
    });
    assert.ok(anchor, 'a message of the conversation is in view above the waiting requests.');

    let visible = await buttonBox();
    for (let attempt = 0; attempt < 10 && !inside(visible); attempt++) {
        await page.waitForTimeout(100);
        visible = await buttonBox();
    }
    assert.ok(inside(visible),
        `The first approval is visible in the conversation: ${JSON.stringify({ visible, scrollArea })}.`);

    const decisionRequest = () => page.waitForRequest(request => request.method() === 'POST'
        && /\/tool-calls\/[^/]+\/decision$/.test(new URL(request.url()).pathname), { timeout: 5000 })
        .catch(() => null);
    const decided = () => page.waitForResponse(response => response.request().method() === 'POST'
        && /\/tool-calls\/[^/]+\/decision$/.test(new URL(response.url()).pathname), { timeout: 15000 })
        .catch(() => null);

    const answeredCard = command => page.getByRole('button', { name: new RegExp(command) });
    const first = decided();
    const requested = decisionRequest();
    await click(approves.first());
    assert.ok(await requested, 'The approval click sends a decision request.');
    const firstResponse = await first;
    assert.ok(firstResponse?.ok(), `The decision was answered with ${firstResponse?.status() ?? 'no response'}.`);
    await answeredCard('sample check 1').waitFor({ state: 'attached' });
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label')?.includes('sample check 1'));
    assert.equal(await approves.count(), 2, 'the other two requests still wait below the answered one.');

    // Focus and the queued reading-position restoration can reach the semantic tree on separate frames.
    await page.waitForFunction(anchor => {
        const top = document.getElementById(anchor.id)?.getBoundingClientRect().top;
        return top !== undefined && Math.abs(top - anchor.top) <= 4;
    }, anchor, { timeout: 5000 });
    const afterPointer = await page.evaluate(id => document.getElementById(id)?.getBoundingClientRect().top ?? null, anchor.id);
    assert.ok(afterPointer !== null, 'the message being read is still on the page after the card changed.');
    assert.ok(Math.abs(afterPointer - anchor.top) <= 4,
        `the message being read moved ${Math.abs(afterPointer - anchor.top)}px when the approval was sent.`);

    const second = decided();
    const secondRequested = decisionRequest();
    await approves.first().press('Enter');
    assert.ok(await secondRequested, 'The keyboard press sends a decision request.');
    const secondResponse = await second;
    assert.ok(secondResponse?.ok(), `The decision was answered with ${secondResponse?.status() ?? 'no response'}.`);
    await answeredCard('sample check 2').waitFor({ state: 'attached' });
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label')?.includes('sample check 2'));
    assert.equal(await approves.count(), 1, 'one request is still waiting below the two answered ones.');

    // Focus and the queued reading-position restoration can reach the semantic tree on separate frames.
    await page.waitForFunction(anchor => {
        const top = document.getElementById(anchor.id)?.getBoundingClientRect().top;
        return top !== undefined && Math.abs(top - anchor.top) <= 4;
    }, anchor, { timeout: 5000 });
    const afterKeyboard = await page.evaluate(id => document.getElementById(id)?.getBoundingClientRect().top ?? null, anchor.id);
    assert.ok(afterKeyboard !== null, 'the message being read is still on the page after the run events arrived.');
    assert.ok(Math.abs(afterKeyboard - anchor.top) <= 4,
        `the message being read moved ${Math.abs(afterKeyboard - anchor.top)}px when the run events arrived.`);

    assert.equal(approvalDecisions.length, 2, 'each request was answered once.');
    assert.deepEqual(approvalDecisions.map(decision => decision.toolCallId), approvalCallIds.slice(0, 2),
        'the first two waiting calls were the ones answered.');
    assert.ok(approvalDecisions.every(decision => decision.approved), 'both approvals were sent as approved.');

    const seq = approvalInitialEvents.length + approvalAnswerEvents.length;
    const finished = approvalCallIds.slice(0, 2).map((toolCallId, index) => approvalEvent(seq + index + 1, 'tool.completed', {
        toolCallId, outcome: 'completed', isError: false, preview: '{}', durationMs: 200,
    }));
    approvalAnswerEvents.push(...finished);
    approvalStreams.forEach(stream => sendApprovalEvents(stream, finished));
    await page.waitForFunction(() => {
        const active = document.activeElement;
        return active?.getAttribute('aria-label')?.includes('Ran a command 2 times')
            && active.getAttribute('aria-expanded') !== 'true';
    });

    approvalStreams.forEach(stream => stream.end());
    process.stdout.write(`approval position ${width} ${theme}: passed\n`);
    progress(`approval position ${width} ${theme}`);
}

/**
 * Captures each scene against a running server. A scene is
 * { name, path, title?, signedOut?, height?, hold?, fail?, steps?, nativeWait?, settle? }, where
 * hold and fail name the end of an API path whose requests are left unanswered (loading) or answered 503 (failed);
 * a step is one of
 * { click: { role, name } }, { focus: { role, name } }, { type: text }, { key: name }, { wheel: pixels },
 * { seen: { role, name } }, { wait: ms }. The native app is a canvas, so its controls are found in the tree the
 * platform builds for assistive technology and pressed with a dispatched click, as above. Console errors are
 * recorded per picture in captures.json beside the pictures, not treated as failures: a live server answers some
 * requests with 401 or 404 on purpose.
 */
// The conversation's header names the bot (#1473). At every width the More menu holds the way to the side chats;
// at 360 px their own button stands down so the name keeps its room, and call and video call stay one press away.
async function checkConversationHeader(page, botName, width) {
    const heading = page.getByRole('heading', { name: botName, exact: true }).first();
    await heading.waitFor({ state: 'attached', timeout: 10000 });
    await page.getByRole('button', { name: 'Call', exact: true }).waitFor({ state: 'visible', timeout: 10000 });
    await page.getByRole('button', { name: 'Video call', exact: true }).waitFor({ state: 'visible', timeout: 10000 });
    const sideChats = page.getByRole('button', { name: 'Side chats', exact: true });
    if (width === 360) {
        assert.equal(await sideChats.count(), 0,
            'At 360 px the side chats open from the header menu alone, so the name keeps its room.');
    } else {
        await sideChats.waitFor({ state: 'attached', timeout: 10000 });
    }
    const menu = page.getByRole('button', { name: `More about ${botName}`, exact: true });
    await menu.waitFor({ state: 'attached', timeout: 10000 });
    await menu.dispatchEvent('click');
    const sideChatsWay = page.getByRole('menuitem', { name: 'Side chats', exact: true });
    await sideChatsWay.waitFor({ state: 'visible', timeout: 10000 });
    await page.keyboard.press('Escape');
    await sideChatsWay.waitFor({ state: 'hidden', timeout: 10000 });
    const [headingBox, menuBox] = await Promise.all([settledCanvasBounds(page, heading), settledCanvasBounds(page, menu)]);
    assert(headingBox && menuBox, 'The name and the menu have boxes in the header.');
    assert(headingBox.width >= 32 && headingBox.height > 0,
        `The name has visible room at ${width}px: ${JSON.stringify(headingBox)}`);
    assert(headingBox.x >= 0 && headingBox.x + headingBox.width <= width + 1,
        `The name stays on the ${width}px screen: ${JSON.stringify(headingBox)}`);
    assert(headingBox.x + headingBox.width <= menuBox.x + 1,
        `The name and the menu never overlap: ${JSON.stringify(headingBox)} vs ${JSON.stringify(menuBox)}`);
}

async function checkPhoneNavLayout(page, width) {
    const nav = page.getByRole('navigation', { name: 'DroverHand', exact: true });
    await nav.waitFor({ state: 'visible', timeout: 5000 });
    const items = [
        nav.getByRole('link', { name: 'Chats', exact: true }),
        nav.getByRole('link', { name: 'Projects', exact: true }),
        nav.getByRole('link', { name: 'Crew', exact: true }),
        nav.getByRole('button', { name: 'Connections', exact: true }),
        nav.getByRole('button', { name: 'Settings for Sample person', exact: true }),
    ];
    const boxes = [];
    for (const item of items) {
        await item.waitFor({ state: 'visible', timeout: 5000 });
        const box = await settledCanvasBounds(page, item);
        assert(box && box.width > 0 && box.height >= 44, `PhoneNav item ${item} has invalid bounds: ${JSON.stringify(box)}`);
        assert(box.x >= 0 && box.x + box.width <= width + 1, `PhoneNav item overflows ${width}px viewport: ${JSON.stringify(box)}`);
        boxes.push(box);
    }
    if (width === 1280) {
        for (const [index, box] of boxes.entries()) {
            assert(box.x < 2 && box.width < 128, 'Desktop destinations occupy the left rail');
            assert(box.y + box.height <= page.viewportSize().height);
            if (index > 0) {
                assert(boxes[index - 1].y + boxes[index - 1].height <= box.y + 1, 'Rail destinations overlap');
            }
        }
        return;
    }
    const rowY = boxes[0].y;
    for (let index = 0; index < boxes.length; index++) {
        assert(Math.abs(boxes[index].y - rowY) <= 2, `PhoneNav item ${index} wrapped to another row.`);
        if (index > 0) {
            assert(boxes[index - 1].x + boxes[index - 1].width <= boxes[index].x + 1, `PhoneNav items ${index - 1} and ${index} overlap.`);
        }
    }
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    assert.equal(overflow, false, `Horizontal overflow detected in PhoneNav at ${width}px.`);
}

async function checkProjectListKeyboard(page, width, theme) {
    const add = page.getByRole('button', { name: 'New project', exact: true });
    await add.focus();
    await page.keyboard.press('Enter');
    const field = page.getByRole('textbox', { name: 'Name', exact: true });
    await field.waitFor({ state: 'attached', timeout: 5000 });
    await page.screenshot({ path: path.join(pictures, `project-new-dialog-${width}-${theme}.png`) });
    await page.getByRole('button', { name: 'Create project', exact: true }).dispatchEvent('click');
    await waitForShown(page, 'Enter a name for the project.');
    await page.screenshot({ path: path.join(pictures, `project-new-refusal-${width}-${theme}.png`) });
    await field.focus();
    await page.keyboard.type('Draft');
    await page.waitForTimeout(150);
    assert.equal(await field.inputValue(), 'Draft');
    await page.keyboard.press('Tab');
    const activeName = await page.evaluate(() => document.activeElement?.getAttribute('aria-label') || document.activeElement?.textContent?.trim());
    assert.ok(['Cancel', 'Create project'].includes(activeName),
        `Expected Tab from Name to stay in the dialog, got ${activeName}`);
    await page.getByRole('button', { name: 'Cancel', exact: true }).dispatchEvent('click');
    await field.waitFor({ state: 'detached', timeout: 5000 });
    await focusWhenSettled(page, add, 'New project');
    await page.keyboard.press('Enter');
    await field.waitFor({ state: 'attached', timeout: 5000 });
    assert.equal(await field.inputValue(), '', 'Reopening New project must start with an empty Name field');
    assert.equal(await shown(page, 'Enter a name for the project.').count(), 0,
        'Reopening New project must clear the previous refusal');
    await focusSettled(page);
    assert(await field.evaluate(element => document.activeElement === element), 'Reopening puts focus in Name.');
    await page.keyboard.type('New');
    await focusSettled(page);
    assert.equal(await field.inputValue(), 'New', 'The reopened field takes keyboard input without a click.');
    await page.keyboard.press('Escape');
    await field.waitFor({ state: 'detached', timeout: 5000 });
}

async function checkProjectDraftsAndKeyboard(page, width, theme) {
    await page.getByRole('button', { name: 'Edit project', exact: true }).dispatchEvent('click');
    const nameField = page.getByRole('textbox', { name: 'Name', exact: true });
    const instructionsField = page.getByRole('textbox', { name: 'Instructions', exact: true });
    await nameField.waitFor({ state: 'attached', timeout: 5000 });
    await instructionsField.waitFor({ state: 'attached', timeout: 5000 });
    await page.screenshot({ path: path.join(pictures, `project-edit-sheet-${width}-${theme}.png`) });
    await nameField.focus();
    await page.keyboard.press('ControlOrMeta+a');
    await page.keyboard.type('Weekly draft');
    await instructionsField.focus();
    await page.keyboard.press('ControlOrMeta+a');
    await page.keyboard.type('Keep the typed draft.');
    await page.waitForTimeout(200);

    assert.equal(await nameField.inputValue(), 'Weekly draft',
        "The sheet's Name did not take the typed draft.");
    assert.equal(await instructionsField.inputValue(), 'Keep the typed draft.',
        'Project instructions did not take the typed draft before refreshing.');

    await instructionsField.focus();
    await page.keyboard.press('Home');
    for (let index = 0; index < 5; index++) {
        await page.keyboard.press('ArrowRight');
    }
    for (let index = 0; index < 3; index++) {
        await page.keyboard.press('Shift+ArrowRight');
    }
    await page.keyboard.type('this');
    assert.equal(await instructionsField.inputValue(), 'Keep this typed draft.',
        'Forward selection in the middle of project instructions must replace only the selected word.');

    await page.keyboard.press('Home');
    for (let index = 0; index < 9; index++) {
        await page.keyboard.press('ArrowRight');
    }
    for (let index = 0; index < 4; index++) {
        await page.keyboard.press('Shift+ArrowLeft');
    }
    await page.keyboard.type('the');
    assert.equal(await instructionsField.inputValue(), 'Keep the typed draft.',
        'Backward selection in the middle of project instructions must keep the remaining draft intact.');

    await selectNativeTextRange(instructionsField, 5, 8, 'forward');
    await page.keyboard.type('this');
    assert.equal(await instructionsField.inputValue(), 'Keep this typed draft.',
        'Native forward selection must reach the editor before real keyboard input replaces the selected word.');
    await selectNativeTextRange(instructionsField, 5, 9, 'backward');
    await page.keyboard.type('the');
    assert.equal(await instructionsField.inputValue(), 'Keep the typed draft.',
        'Native backward selection must preserve the rest of the draft.');

    await selectNativeTextRange(instructionsField, 5, 5, 'none');
    await page.keyboard.type('point ');
    assert.equal(await instructionsField.inputValue(), 'Keep point the typed draft.',
        'A native collapsed caret must reach the editor before real keyboard input inserts text.');
    await selectNativeTextRange(instructionsField, 5, 11, 'forward');
    await page.keyboard.press('Backspace');
    assert.equal(await instructionsField.inputValue(), 'Keep the typed draft.',
        'Removing text inserted at a native caret must preserve the remaining draft.');

    await instructionsField.focus();
    await page.keyboard.press('Tab');
    const activeName = await page.evaluate(() => document.activeElement?.getAttribute('aria-label') || document.activeElement?.textContent?.trim());
    assert.ok(['Cancel', 'Save changes'].includes(activeName),
        `Expected Tab from Instructions to stay in the sheet, got ${activeName}`);
    await page.keyboard.press('Escape');
    await page.getByRole('heading', { name: 'Discard changes?', exact: true }).waitFor({ state: 'attached', timeout: 5000 });
    await page.screenshot({ path: path.join(pictures, `project-discard-dialog-${width}-${theme}.png`) });
    await page.getByRole('button', { name: 'Keep editing', exact: true }).dispatchEvent('click');
    await page.getByRole('button', { name: 'Cancel', exact: true }).dispatchEvent('click');
    await page.getByRole('button', { name: 'Discard', exact: true }).dispatchEvent('click');
    await nameField.waitFor({ state: 'detached', timeout: 5000 });
}

async function checkProjectTeam(page, width, theme) {
    const tab = name => page.getByRole('tab', { name, exact: true });
    await tab('Chats').press('End');
    await waitForShown(page, '@sample-helper');
    await waitForShown(page, '@sample-bot');
    await page.screenshot({ path: path.join(pictures, `project-brief-${width}-${theme}.png`) });
    await tab('Brief').press('Home');
    const search = page.getByRole('textbox', { name: 'Find a bot', exact: true });
    await focusWhenSettled(page, page.getByRole('button', { name: 'Edit project', exact: true }), 'Edit project');
    await page.keyboard.press('Enter');
    await focusWhenSettled(page, page.getByRole('button', { name: /^Project bots/ }), 'Project bots');
    await page.keyboard.press('Enter');
    await search.waitFor({ state: 'visible' });
    const last = page.getByRole('checkbox', { name: 'Sample support @support-29', exact: true });
    await focusWhenSettled(page, page.getByRole('button', { name: 'Next bots', exact: true }), 'Next bots');
    await page.keyboard.press('Enter');
    await last.waitFor({ state: 'attached', timeout: 5000 });
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Sample support @support-28', null, { timeout: 5000 });
    await focusSettled(page);
    await page.keyboard.press('Tab');
    await page.waitForFunction(() => document.activeElement?.getAttribute('aria-label') === 'Sample support @support-29', null, { timeout: 5000 });
    await page.screenshot({ path: path.join(pictures, `project-crew-${width}-${theme}.png`) });
    await page.getByRole('button', { name: 'Previous bots', exact: true }).press('Enter');
    await last.waitFor({ state: 'detached', timeout: 5000 });
    await fillInto(page, search, 'sample-hel');
    const helper = page.getByRole('checkbox', { name: 'Sample helper @sample-helper', exact: true });
    await helper.waitFor({ state: 'visible', timeout: 5000 });
    assert.equal(await helper.isChecked(), true);
    await helper.press('Space');
    assert.equal(await helper.isChecked(), false);
    await fillInto(page, search, 'sample-');
    await helper.press('Space');
    assert.equal(await helper.isChecked(), true);
    await focusSettled(page);
    await page.screenshot({ path: path.join(pictures, `project-assignments-${width}-${theme}.png`) });
    await page.getByRole('button', { name: 'Cancel', exact: true }).press('Enter');
    await search.waitFor({ state: 'detached', timeout: 5000 });
    const start = page.getByRole('button', { name: 'New chat', exact: true });
    await start.press('Enter');
    const choice = name => page.getByRole('link', { name, exact: true });
    await choice('Sample helper').waitFor({ state: 'visible' });
    await choice('Sample bot').waitFor({ state: 'visible' });
    assert.equal(await choice('Sample support').count(), 0, 'Only the project’s assigned bots can start chats.');
    await page.screenshot({ path: path.join(pictures, `project-picker-${width}-${theme}.png`) });
    await fillInto(page, search, 'missing');
    await waitForShown(page, 'No matching bots.');
    await fillInto(page, search, '@SAMPLE-HELP');
    await choice('Sample bot').waitFor({ state: 'detached' });
    await choice('Sample helper').waitFor({ state: 'visible' });
    await page.keyboard.press('Escape');
    await search.waitFor({ state: 'detached' });
    await start.press('Enter');
    await choice('Sample bot').waitFor({ state: 'visible' });
    assert.equal(await search.inputValue(), '');
    const created = page.waitForRequest(request => request.method() === 'POST'
        && new URL(request.url()).pathname === `/api/spaces/${spaceId}/bots/${helperBotId}/threads`, { timeout: 5000 });
    await clickOnCanvas(page, choice('Sample helper'));
    assert.equal((await created).postDataJSON().projectId, projectId);
    await page.waitForURL(url => url.pathname === `/projects/${projectId}/chat/${helperBotId}/${thread.id}`, { timeout: 5000 });
}

async function checkProjectMoveFlow(page, width, theme) {
    const address = `/api/spaces/${spaceId}/threads/${projectOutsideThreadId}/project`;
    const write = () => page.waitForResponse(reply => reply.request().method() === 'PUT'
        && new URL(reply.url()).pathname === address && reply.ok());

    await focusSettled(page);
    const moveHere = page.getByRole('button', { name: 'Move a conversation here', exact: true });
    await moveHere.waitFor({ state: 'attached', timeout: 5000 });
    await moveHere.dispatchEvent('click');
    const move = page.getByRole('button', { name: 'Move Quarterly planning to this project', exact: true });
    await move.waitFor({ state: 'attached', timeout: 5000 });
    await page.getByRole('dialog').getByRole('img', { name: bot.name, exact: true }).waitFor({ state: 'visible' });
    await page.screenshot({ path: path.join(pictures, `project-move-dialog-${width}-${theme}.png`) });
    const movedIn = write();
    await move.dispatchEvent('click');
    const inReply = await movedIn;
    assert.equal(JSON.parse(inReply.request().postData() ?? '{}').projectId, projectId,
        'Move in must send this project, not the conversation or its bot');
    await page.getByText('You have no other conversations to move here.', { exact: true })
        .waitFor({ state: 'attached', timeout: 10000 });
    await page.screenshot({ path: path.join(pictures, `project-move-empty-${width}-${theme}.png`) });
    const closeMove = page.getByRole('button', { name: 'Close', exact: true });
    assert.equal(await page.getByRole('button', { name: 'Done', exact: true }).count(), 0);
    await closeMove.dispatchEvent('click');
    const conversation = page.getByRole('link', { name: 'Quarterly planning', exact: true });
    await conversation.waitFor({ state: 'attached', timeout: 5000 });

    await page.screenshot({ path: path.join(pictures, `project-conversation-${width}-${theme}.png`) });
    const more = page.getByRole('button', { name: 'More for Quarterly planning', exact: true });
    await more.waitFor({ state: 'attached', timeout: 5000 });
    await focusSettled(page);
    await more.dispatchEvent('click');
    const moveOut = page.getByRole('menuitem', { name: 'Move out of this project', exact: true });
    await moveOut.waitFor({ state: 'attached', timeout: 5000 });
    const movedOut = write();
    await moveOut.dispatchEvent('click');
    const outReply = await movedOut;
    assert.equal(JSON.parse(outReply.request().postData() ?? '{}').projectId, null,
        'Move out must send no project');
    await conversation.waitFor({ state: 'detached', timeout: 10000 });

    await focusSettled(page);
    await page.getByRole('button', { name: 'More', exact: true }).dispatchEvent('click');
    const removeProject = page.getByRole('menuitem', { name: 'Remove project', exact: true });
    await removeProject.waitFor({ state: 'attached', timeout: 5000 });
    await removeProject.dispatchEvent('click');
    const keepProject = page.getByRole('button', { name: 'Keep project', exact: true });
    await keepProject.waitFor({ state: 'attached', timeout: 5000 });
    await page.screenshot({ path: path.join(pictures, `project-remove-dialog-${width}-${theme}.png`) });
    await keepProject.dispatchEvent('click');
    await keepProject.waitFor({ state: 'detached', timeout: 5000 });

    await page.getByRole('tab', { name: 'Chats', exact: true }).press('ArrowRight');
    const removeFile = page.getByRole('button', { name: 'Remove brief.txt', exact: true });
    await removeFile.waitFor({ state: 'attached', timeout: 5000 });
    await removeFile.dispatchEvent('click');
    const keepFile = page.getByRole('button', { name: 'Keep file', exact: true });
    await keepFile.waitFor({ state: 'attached', timeout: 5000 });
    await page.screenshot({ path: path.join(pictures, `project-remove-file-dialog-${width}-${theme}.png`) });
    await keepFile.dispatchEvent('click');
    await keepFile.waitFor({ state: 'detached', timeout: 5000 });
}

async function selectNativeTextRange(field, start, end, direction) {
    await field.evaluate((element, range) => new Promise((resolve, reject) => {
        const selected = () => {
            clearTimeout(deadline);
            resolve();
        };
        const deadline = setTimeout(() => {
            element.removeEventListener('select', selected);
            reject(new Error('The native text selection event did not arrive.'));
        }, 5000);
        element.addEventListener('select', selected, { once: true });
        element.setSelectionRange(range.start, range.end, range.direction);
    }), { start, end, direction });
}

async function captureLive(origin, folder) {
    const scenes = JSON.parse(await fs.readFile(process.env.DROVER_LIVE_SCENES, 'utf8'));
    const only = process.env.DROVER_LIVE_ONLY?.split(',');
    const themes = process.env.DROVER_LIVE_THEMES?.split(',') ?? ['dark', 'light'];
    const widths = (process.env.DROVER_LIVE_WIDTHS?.split(',') ?? ['1280', '360']).map(Number);
    const browser = await chromium.launch({ headless: true, ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE } : {}), args: ['--no-sandbox'] });
    const record = JSON.parse(await fs.readFile(path.join(folder, 'captures.json'), 'utf8').catch(() => '{}'));
    let signedIn;
    try {
        if (process.env.DROVER_LIVE_EMAIL) {
            const context = await browser.newContext();
            await context.request.get(`${origin}/api/antiforgery`);
            const token = (await context.cookies()).find(cookie => cookie.name === 'XSRF-TOKEN')?.value;
            const answer = await context.request.post(`${origin}/api/sign-in`, {
                headers: { 'X-XSRF-TOKEN': decodeURIComponent(token ?? '') },
                data: { email: process.env.DROVER_LIVE_EMAIL, password: process.env.DROVER_LIVE_PASSWORD },
            });
            assert(answer.ok(), `Signing in answered ${answer.status()} ${await answer.text()}`);
            signedIn = await context.storageState();
            await context.close();
        }
        for (const scene of scenes.filter(scene => !only || only.includes(scene.name))) {
            for (const theme of themes) {
                for (const width of widths) {
                    const context = await browser.newContext({
                        viewport: { width, height: scene.height ?? 1000 },
                        reducedMotion: 'reduce',
                        serviceWorkers: 'block',
                        ...(scene.signedOut || !signedIn ? {} : { storageState: signedIn }),
                    });
                    await context.addInitScript(theme => localStorage.setItem('drover.theme', theme), theme);
                    const page = await context.newPage();
                    const errors = [];
                    page.on('pageerror', error => errors.push(String(error)));
                    page.on('console', message => message.type() === 'error' && errors.push(message.text()));
                    const name = `${scene.name}-${width}-${theme}`;
                    // A loading state is an API request held unanswered; a failed state is one answered 503.
                    if (scene.hold || scene.fail) {
                        await page.route(url => url.pathname.startsWith('/api/') && url.pathname.endsWith(scene.hold ?? scene.fail), async route => {
                            if (scene.fail) {
                                await route.fulfill({ status: 503, json: { title: 'Sample: the server is unavailable.', status: 503 } });
                            }
                        });
                    }
                    try {
                        await page.goto(`${origin}${scene.path}`);
                        await page.locator('.uno-loader').waitFor({ state: 'hidden', timeout: 60000 });
                        if (scene.title) {
                            await page.waitForFunction(title => document.title.startsWith(title), scene.title, { timeout: 15000 });
                        }
                        // The app starts and reads its data before it can be acted on.
                        await page.waitForTimeout(scene.nativeWait ?? Number(process.env.DROVER_LIVE_NATIVE_WAIT ?? 1500));
                        for (const step of scene.nativeSteps ?? scene.steps ?? []) {
                            await perform(page, step);
                        }
                        await page.waitForTimeout(scene.settle ?? 600);
                        await fs.mkdir(folder, { recursive: true });
                        await page.screenshot({ path: path.join(folder, `${name}.png`) });
                        record[name] = { url: page.url(), title: await page.title(), errors };
                        process.stdout.write(`${name}: captured\n`);
                    } catch (failure) {
                        record[name] = { url: page.url(), failed: String(failure).split('\n')[0], errors };
                        process.stdout.write(`${name}: FAILED ${String(failure).split('\n')[0]}\n`);
                    }
                    await context.close();
                }
            }
        }
    } finally {
        await fs.writeFile(path.join(folder, 'captures.json'), `${JSON.stringify(record, null, 2)}\n`);
        await browser.close();
    }
}

async function perform(page, step) {
    const find = target => page.getByRole(target.role, { name: target.name, exact: target.exact ?? true }).first();
    if (step.click) {
        await find(step.click).dispatchEvent('click');
    } else if (step.focus) {
        await find(step.focus).focus();
    } else if (step.type !== undefined) {
        await page.keyboard.type(step.type);
    } else if (step.key) {
        await page.keyboard.press(step.key);
    } else if (step.wheel) {
        await page.mouse.move(page.viewportSize().width / 2, 500);
        await page.mouse.wheel(0, step.wheel);
    } else if (step.seen) {
        await find(step.seen).waitFor({ state: 'attached', timeout: 15000 });
    }
    await page.waitForTimeout(step.wait ?? 300);
}
