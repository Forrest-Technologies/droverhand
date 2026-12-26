package com.forresttechnologies.drover.companion

import android.Manifest
import android.app.Activity
import android.app.Application
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioManager
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.provider.DocumentsContract
import android.security.advancedprotection.AdvancedProtectionManager
import androidx.annotation.RequiresApi
import androidx.core.content.ContextCompat
import com.forresttechnologies.drover.companion.core.CompanionJobRouter
import com.forresttechnologies.drover.companion.core.CompanionUpdates
import com.forresttechnologies.drover.companion.core.ConnectorApi
import com.forresttechnologies.drover.companion.core.ConnectorClients
import com.forresttechnologies.drover.companion.core.ConnectorCredential
import com.forresttechnologies.drover.companion.core.ConnectorHttp
import com.forresttechnologies.drover.companion.core.ConnectorLoop
import com.forresttechnologies.drover.companion.core.ConnectorScreen
import com.forresttechnologies.drover.companion.core.ConnectorStateRequest
import com.forresttechnologies.drover.companion.core.ConnectorTokenStore
import com.forresttechnologies.drover.companion.core.FolderTreeJobs
import com.forresttechnologies.drover.companion.core.FolderTreePath
import com.forresttechnologies.drover.companion.core.OfferedFolder
import com.forresttechnologies.drover.companion.core.PhoneSession
import com.forresttechnologies.drover.companion.core.PhoneSettings
import com.forresttechnologies.drover.companion.core.ScreenDriver
import com.forresttechnologies.drover.companion.core.ScreenFrames
import com.forresttechnologies.drover.companion.core.ScreenMemory
import com.forresttechnologies.drover.companion.cellular.CellularCalls
import com.forresttechnologies.drover.companion.core.PhoneGuide
import com.forresttechnologies.drover.companion.core.shouldPauseForTouch
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.asExecutor
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import rikka.shizuku.Shizuku
import java.util.concurrent.Executor
import java.util.concurrent.atomic.AtomicBoolean

data class PendingPairConfirmation(
    val credential: ConnectorCredential,
)

data class CompanionUiState(
    val initialized: Boolean = false,
    val credential: ConnectorCredential? = null,
    val pendingConfirmation: PendingPairConfirmation? = null,
    val connectionStatus: ConnectorLoop.ConnectionStatus = ConnectorLoop.ConnectionStatus.Stopped,
    val paused: Boolean = false,
    val consentPending: Boolean = false,
    val activeBotLabel: String? = null,
    val settings: PhoneSettings = PhoneSettings(),
    val accessibilityEnabled: Boolean = false,
    val advancedProtection: Boolean = false,
    val onACall: Boolean = false,
    val batteryUnrestricted: Boolean = false,
    val notificationsPermissionGranted: Boolean = false,
    val notificationsReady: Boolean = false,
    val notificationPermissionDenied: Boolean = false,
    val notificationAccessEnabled: Boolean = false,
    val cellularError: String? = null,
    val cellularConfigured: Boolean = false,
    val cellularEnabled: Boolean = false,
    val cellularSetupInProgress: Boolean = false,
    val simPaused: Boolean = false,
    val updateAvailable: CompanionUpdates.UpdateAvailable? = null,
    val busy: Boolean = false,
    val errorMessage: String? = null,
)

class CompanionApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        CompanionRuntime.init(this)
    }
}

/**
 * Application-scoped runtime that coordinates the connector loop, Android services,
 * persisted Keystore credentials, local safeguard switches, SAF folder permissions,
 * and reactive UI state.
 */
object CompanionRuntime {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private lateinit var appContext: Context
    private lateinit var tokenStore: KeystoreTokenStore
    private lateinit var preferences: CompanionPreferences
    private lateinit var safTree: SafFolderTree

    private var loopJob: Job? = null
    @Volatile private var activeJob: Job? = null
    private lateinit var clients: ConnectorClients
    @Volatile private var connectorGeneration = 0L
    private var statusGeneration = 0L
    private var statusJob: Job? = null
    private var cellularSetupJob: Job? = null
    private val stateMutex = Mutex()
    private val screenSession = PhoneSession()
    private val pairingDecision = AtomicBoolean(false)

    private val _state = MutableStateFlow(CompanionUiState())
    val state: StateFlow<CompanionUiState> = _state.asStateFlow()

    fun init(context: Context) {
        if (::appContext.isInitialized) return
        appContext = context.applicationContext
        ScreenNotices.ensureChannels(appContext)
        tokenStore = KeystoreTokenStore(appContext)
        clients = ConnectorClients(tokenStore)
        preferences = CompanionPreferences(appContext)
        safTree = SafFolderTree(appContext) { _state.value.settings.offeredFolder }

        // Shizuku can deliver or revoke its binder while the settings screen stays open.
        Shizuku.addBinderReceivedListener { refreshSystemStatus() }
        Shizuku.addBinderDeadListener { refreshSystemStatus() }
        watchSetup()

        val loadedSettings = preferences.load()
        _state.update { it.copy(settings = loadedSettings, paused = loadedSettings.paused, simPaused = loadedSettings.simPaused) }
        refreshSystemStatus()

        scope.launch {
            val saved = tokenStore.load()
            _state.update { it.copy(initialized = true, credential = saved) }
            if (saved != null && ScreenService.current() != null) {
                restartConnector()
            }
            checkForUpdates()
        }
    }

    fun isPaused(): Boolean = _state.value.paused

    /** What Android tells of while the setup list stays open. The rest is read when the person comes back. */
    private fun watchSetup() {
        val executor = Dispatchers.IO.asExecutor()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            appContext.getSystemService(AudioManager::class.java)
                ?.addOnModeChangedListener(executor) { refreshSystemStatus() }
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.BAKLAVA) watchAdvancedProtection(executor)
    }

    @RequiresApi(Build.VERSION_CODES.BAKLAVA)
    private fun watchAdvancedProtection(executor: Executor) {
        appContext.getSystemService(AdvancedProtectionManager::class.java)
            ?.registerAdvancedProtectionCallback(executor) { refreshSystemStatus() }
    }

    private fun advancedProtectionOn(): Boolean = Build.VERSION.SDK_INT >= Build.VERSION_CODES.BAKLAVA &&
        appContext.getSystemService(AdvancedProtectionManager::class.java)?.isAdvancedProtectionEnabled == true

    /** The audio mode needs no permission, and a call of any app sets it. */
    private fun onACall(): Boolean = when (appContext.getSystemService(AudioManager::class.java)?.mode) {
        AudioManager.MODE_IN_CALL, AudioManager.MODE_IN_COMMUNICATION -> true
        else -> false
    }

    @Synchronized
    fun refreshSystemStatus() {
        if (!::appContext.isInitialized) return
        val generation = ++statusGeneration
        statusJob?.cancel()
        statusJob = scope.launch(Dispatchers.IO) {
            val notifGranted = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                ContextCompat.checkSelfPermission(appContext, Manifest.permission.POST_NOTIFICATIONS) ==
                    PackageManager.PERMISSION_GRANTED
            } else {
                true
            }
            val screenOn = ScreenService.current() != null
            val listenerOn = NotificationReader.isEnabled(appContext)
            val notificationsReady = ScreenNotices.notificationsReady(appContext)
            val configured = CellularCalls.isConfigured(appContext)
            val enabled = CellularCalls.isEnabled(appContext)
            val advancedProtection = advancedProtectionOn()
            val onACall = onACall()
            val batteryUnrestricted = appContext.getSystemService(PowerManager::class.java)
                ?.isIgnoringBatteryOptimizations(appContext.packageName) == true
            if (generation != statusGeneration) return@launch
            _state.update {
                it.copy(
                    accessibilityEnabled = screenOn,
                    advancedProtection = advancedProtection,
                    onACall = onACall,
                    batteryUnrestricted = batteryUnrestricted,
                    notificationsPermissionGranted = notifGranted,
                    notificationsReady = notificationsReady,
                    notificationPermissionDenied = if (notificationsReady) false else it.notificationPermissionDenied,
                    notificationAccessEnabled = listenerOn,
                    cellularConfigured = configured,
                    cellularEnabled = enabled,
                )
            }
        }
    }

    fun noteNotificationDenied() {
        _state.update { it.copy(notificationPermissionDenied = true) }
    }

    /** Starts the one-time SIM setup. Android asks for the remaining approvals in its own dialogs. */
    fun setUpCellular(activity: Activity) {
        if (Build.VERSION.SDK_INT < 36) return
        cellularSetupJob?.cancel()
        val cleared = _state.value.settings.copy(simPaused = false, askBeforeContinuing = true, announceAsAi = true)
        preferences.save(cleared)
        _state.update {
            it.copy(
                settings = cleared,
                simPaused = false,
                cellularError = null,
                cellularSetupInProgress = true,
            )
        }
        CellularCalls.enable(activity)
        cellularSetupJob = scope.launch {
            while (isActive) {
                delay(1_000)
                if (!CellularCalls.setupRunning()) {
                    val configured = CellularCalls.isConfigured(appContext)
                    val enabled = CellularCalls.isEnabled(appContext)
                    _state.update {
                        it.copy(
                            cellularSetupInProgress = false,
                            cellularConfigured = configured,
                            cellularEnabled = enabled,
                            simPaused = false,
                        )
                    }
                    return@launch
                }
            }
        }
    }

    fun pauseCellular() {
        cellularSetupJob?.cancel()
        cellularSetupJob = null
        val paused = _state.value.settings.copy(simPaused = true)
        preferences.save(paused)
        _state.update { it.copy(settings = paused, simPaused = true) }
        CellularCalls.disable(appContext)
        refreshSystemStatus()
    }

    fun onScreenServiceConnected(service: ScreenService) {
        refreshSystemStatus()
        if (_state.value.credential != null && _state.value.pendingConfirmation == null) {
            ScreenNotices.showStatus(service, _state.value.paused, _state.value.activeBotLabel)
            restartConnector()
        }
    }

    fun onScreenServiceDisconnected() {
        val credential = _state.value.credential
        val generation = stopConnector()
        if (credential != null) {
            scope.launch {
                stateMutex.withLock {
                    if (generation == connectorGeneration) {
                        runCatching {
                            clients.of(credential).sendState(stateRequest(null))
                        }
                    }
                }
            }
        }
        ScreenNotices.resetDecisions()
        if (::appContext.isInitialized) {
            ScreenNotices.clearConsent(appContext)
            ScreenNotices.clearStatus(appContext)
        }
        refreshSystemStatus()
    }

    fun onScreenInterrupted() {
        // Android can interrupt accessibility feedback even when no bot holds the screen.
        if (_state.value.activeBotLabel != null) setPaused(true)
    }

    fun onPhysicalTouchDetected(foregroundPackage: () -> String?) {
        val current = _state.value
        if (current.settings.shouldPauseForTouch(
                // Between two steps of a bot the phone is still the bot's.
                controlling = current.activeBotLabel != null || screenSession.controlling(),
                consentPending = current.consentPending,
                foregroundPackage = foregroundPackage,
            )
        ) {
            setPaused(true)
        }
    }

    fun setPaused(paused: Boolean) {
        if (paused) {
            _state.update { it.copy(paused = true) }
            screenSession.release()
            activeJob?.cancel()
            activeJob = null
            ScreenService.current()?.overlay?.clear()
            if (::appContext.isInitialized) ScreenNotices.clearConsent(appContext)
        }
        val updated = _state.value.settings.copy(paused = paused)
        preferences.save(updated)
        _state.update {
            it.copy(
                paused = paused,
                settings = updated,
                activeBotLabel = if (paused) null else it.activeBotLabel,
                consentPending = if (paused) false else it.consentPending,
            )
        }
        if (::appContext.isInitialized && ScreenService.current() != null) {
            ScreenNotices.showStatus(appContext, paused, _state.value.activeBotLabel)
        }
    }

    fun clearError() {
        _state.update { it.copy(errorMessage = null) }
    }

    fun beginPairing(address: String, code: String) {
        val check = ConnectorHttp.check(address)
        val origin = check.origin
        if (origin == null) {
            _state.update { it.copy(errorMessage = check.refusal ?: ConnectorHttp.INVALID_ADDRESS_SENTENCE) }
            return
        }
        if (code.isBlank()) {
            _state.update { it.copy(errorMessage = "Enter the one-time pairing code from DroverHand.") }
            return
        }
        scope.launch {
            _state.update { it.copy(busy = true, errorMessage = null) }
            try {
                val phoneName = Build.MODEL?.takeIf { it.isNotBlank() } ?: "Android phone"
                val cred = ConnectorApi.pair(
                    origin = origin,
                    code = code,
                    name = phoneName,
                    version = BuildConfig.VERSION_NAME,
                )
                _state.update {
                    it.copy(
                        busy = false,
                        pendingConfirmation = PendingPairConfirmation(cred),
                    )
                }
            } catch (error: Exception) {
                _state.update {
                    it.copy(
                        busy = false,
                        errorMessage = error.message ?: "Could not pair this phone.",
                    )
                }
            }
        }
    }

    fun confirmPairing() {
        val pending = _state.value.pendingConfirmation ?: return
        if (!pairingDecision.compareAndSet(false, true)) return
        _state.update { it.copy(busy = true, errorMessage = null) }
        scope.launch {
            try {
                resetCellular()
                tokenStore.save(pending.credential)
                _state.update {
                    it.copy(
                        credential = pending.credential,
                        pendingConfirmation = null,
                        busy = false,
                        errorMessage = null,
                    )
                }
                if (ScreenService.current() != null) {
                    ScreenNotices.showStatus(appContext, _state.value.paused, null)
                    restartConnector()
                }
            } catch (error: Exception) {
                _state.update {
                    it.copy(
                        busy = false,
                        errorMessage = error.message ?: "The phone could not keep the pairing token.",
                    )
                }
            } finally {
                pairingDecision.set(false)
            }
        }
    }

    fun declinePairing() {
        val pending = _state.value.pendingConfirmation ?: return
        if (!pairingDecision.compareAndSet(false, true)) return
        _state.update { it.copy(busy = true, pendingConfirmation = null, errorMessage = null) }
        scope.launch {
            var failure: String? = null
            try {
                val pendingStore = object : ConnectorTokenStore {
                    override suspend fun load(): ConnectorCredential = pending.credential
                    override suspend fun save(credential: ConnectorCredential) = Unit
                    override suspend fun delete() = Unit
                }
                val api = ConnectorApi(pending.credential.origin, pendingStore)
                api.removeSelf()
            } catch (_: Exception) {
                failure = "The connector is still on the server. Remove it from the Computers page."
            } finally {
                _state.update {
                    it.copy(
                        busy = false,
                        credential = null,
                        errorMessage = failure,
                    )
                }
                pairingDecision.set(false)
            }
        }
    }

    private fun resetCellular() {
        cellularSetupJob?.cancel()
        CellularCalls.reset(appContext)
        updateSettings { it.copy(simPaused = false, askBeforeContinuing = true, announceAsAi = true) }
        _state.update {
            it.copy(cellularEnabled = false, cellularConfigured = false, cellularSetupInProgress = false,
                simPaused = false, cellularError = null)
        }
    }

    fun unpair() {
        val cred = _state.value.credential ?: return
        scope.launch {
            _state.update { it.copy(busy = true) }
            stopConnector()
            resetCellular()
            ScreenNotices.resetDecisions()
            ScreenNotices.clearConsent(appContext)
            ScreenNotices.clearStatus(appContext)
            try {
                clients.of(cred).removeSelf()
            } catch (_: Exception) {
                tokenStore.delete()
            } finally {
                _state.update {
                    it.copy(
                        busy = false,
                        credential = null,
                        connectionStatus = ConnectorLoop.ConnectionStatus.Stopped,
                        activeBotLabel = null,
                        consentPending = false,
                    )
                }
            }
        }
    }

    fun updateSettings(transform: (PhoneSettings) -> PhoneSettings) {
        val updated = transform(_state.value.settings)
        preferences.save(updated)
        _state.update { it.copy(settings = updated) }
    }

    fun setOfferedFolder(treeUri: Uri) {
        val flags = Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION
        try {
            appContext.contentResolver.takePersistableUriPermission(treeUri, flags)
        } catch (_: Exception) {
            // Best-effort; SafFolderTree verifies permission before serving any job.
        }
        val old = _state.value.settings.offeredFolder
        if (old != null && old.uri != treeUri.toString()) {
            releaseFolderPermission(old.uri)
        }
        val docId = DocumentsContract.getTreeDocumentId(treeUri)
        val rawName = docId.substringAfterLast(':').substringAfterLast('/')
        val cleanName = FolderTreePath.rootName(rawName)
        updateSettings { it.copy(offeredFolder = OfferedFolder(treeUri.toString(), cleanName)) }
        if (_state.value.credential != null && ScreenService.current() != null) {
            restartConnector()
        }
    }

    fun clearOfferedFolder() {
        val old = _state.value.settings.offeredFolder
        if (old != null) releaseFolderPermission(old.uri)
        updateSettings { it.copy(offeredFolder = null) }
        if (_state.value.credential != null && ScreenService.current() != null) {
            restartConnector()
        }
    }

    private fun releaseFolderPermission(uriString: String) {
        try {
            val flags = Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION
            appContext.contentResolver.releasePersistableUriPermission(Uri.parse(uriString), flags)
        } catch (_: Exception) {
            // Ignore if already revoked.
        }
    }

    private fun stateRequest(screen: ConnectorScreen?): ConnectorStateRequest {
        val folders = listOfNotNull(safTree.offered)
        return ConnectorStateRequest(
            folders = folders,
            agents = emptyList(),
            version = BuildConfig.VERSION_NAME,
            allowRoutines = false,
            allowShared = false,
            screen = screen,
            browserEnabled = false,
        )
    }

    private fun currentScreen(): ConnectorScreen? {
        val phone = ScreenService.current()?.phoneScreen ?: return null
        return ConnectorScreen(width = phone.displayWidth, height = phone.displayHeight, platform = "android")
    }

    /** Android and the person start and stop it from different threads. Only one may run. */
    @Synchronized
    private fun restartConnector() {
        val generation = stopConnector()
        val cred = _state.value.credential ?: return
        val api = clients.of(cred)

        val folderJobs = FolderTreeJobs(safTree)
        val memory = ScreenMemory()
        var jobStartedAt = 0L
        val loop = ConnectorLoop(
            api = api,
            stateProvider = {
                // Android does not say when the person takes a permission back.
                refreshSystemStatus()
                stateRequest(currentScreen())
            },
            statePublisher = { state ->
                stateMutex.withLock {
                    if (generation == connectorGeneration) api.sendState(state)
                }
            },
            executor = { job ->
                val svc = ScreenService.current()
                jobStartedAt = svc?.overlay?.now() ?: 0L
                val generationStillCurrent = { generation == connectorGeneration }
                val screenJob = job.kind.startsWith("screen_")
                val conversation = if (screenJob) {
                    job.request?.jsonObject?.get("conversation")?.jsonPrimitive?.content.orEmpty()
                } else ""
                if (screenJob) {
                    svc?.phoneScreen?.botName = (job.request?.jsonObject?.get("bot") as? JsonPrimitive)?.contentOrNull.orEmpty()
                }
                val observed = svc?.phoneScreen?.let { driver ->
                    object : ScreenDriver by driver {
                        override suspend fun requestConversationConsent(
                            conversationId: String,
                            botName: String,
                        ): Boolean {
                            _state.update { it.copy(consentPending = true) }
                            try {
                                return driver.requestConversationConsent(conversationId, botName)
                            } finally {
                                if (generationStillCurrent()) _state.update { it.copy(consentPending = false) }
                            }
                        }
                    }
                }
                fun holdScreen(control: Boolean) {
                    if (!generationStillCurrent() || isPaused()) throw CancellationException()
                    if (screenSession.begin(conversation, control)) {
                        svc?.phoneScreen?.clearTargets()
                        memory.clear()
                    }
                }
                val router = CompanionJobRouter(
                    screen = observed,
                    folderJobs = folderJobs,
                    choicesProvider = { _state.value.settings.toScreenChoices() },
                    onControl = {
                        holdScreen(control = true)
                        val label = "A bot is using this screen."
                        _state.update { it.copy(activeBotLabel = label) }
                        ScreenNotices.showStatus(appContext, isPaused(), label)
                    },
                    // No label and no control here: those make a touch count as taking the screen back.
                    onShow = { holdScreen(control = false) },
                    memory = memory,
                )
                if (!screenJob || observed == null) {
                    router.execute(job)
                } else coroutineScope {
                    // The heartbeat owns this work too. A cancelled claim must not outlive its prompt.
                    val running = async(start = CoroutineStart.LAZY) {
                        ScreenNotices.ensureChannels(appContext)
                        if (job.unattended || job.shared || conversation.isBlank()) {
                            FolderTreeJobs.error(PhoneGuide.INCOMPLETE_SENTENCE)
                        } else if (!screenSession.available(conversation)) {
                            FolderTreeJobs.error("Another conversation is using the phone. Wait two minutes or pause and resume.")
                        } else if (!ScreenNotices.notificationsReady(appContext)) {
                            refreshSystemStatus()
                            FolderTreeJobs.error("Turn on screen status and permission notifications for DroverHand Companion.")
                        } else {
                            router.execute(job)
                        }
                    }
                    activeJob = running
                    try {
                        running.await()
                    } catch (cancelled: CancellationException) {
                        currentCoroutineContext().ensureActive()
                        if (!isPaused()) throw cancelled
                        FolderTreeJobs.error(PhoneGuide.PAUSED_SENTENCE)
                    } finally {
                        if (activeJob === running) {
                            activeJob = null
                            if (generationStillCurrent()) {
                                if (_state.value.activeBotLabel != null) screenSession.finish(conversation)
                                _state.update { it.copy(activeBotLabel = null, consentPending = false) }
                                // Restore Resume even if Android dismissed the ongoing notification.
                                ScreenNotices.showStatus(appContext, isPaused(), null, requestedWhilePaused = true)
                            }
                        }
                    }
                }
            },
            frame = { job ->
                val phone = ScreenService.current()?.phoneScreen
                val window = ScreenFrames.window(job)
                val conversation = job.request?.jsonObject?.get("conversation")?.jsonPrimitive?.content.orEmpty()
                val choices = _state.value.settings.toScreenChoices()
                // Marks need no yes, but a picture of the person's app does not leave without one.
                val allowed = ScreenNotices.decision(conversation) ?: !choices.askForEachApp
                if (phone == null || window == null || !allowed || !screenSession.available(conversation)) {
                    null
                } else {
                    phone.frame(window, choices, jobStartedAt)?.takeIf { generation == connectorGeneration && !isPaused() }
                }
            },
            onStatusChange = { status ->
                if (generation == connectorGeneration) _state.update { it.copy(connectionStatus = status) }
            },
            onRemoved = { sentence ->
                if (generation != connectorGeneration) throw CancellationException()
                resetCellular()
                ScreenService.current()?.overlay?.clear()
                tokenStore.delete()
                ScreenNotices.resetDecisions()
                ScreenNotices.clearConsent(appContext)
                ScreenNotices.clearStatus(appContext)
                _state.update {
                    it.copy(
                        credential = null,
                        connectionStatus = ConnectorLoop.ConnectionStatus.Removed,
                        activeBotLabel = null,
                        consentPending = false,
                        errorMessage = sentence,
                    )
                }
            },
        )
        loopJob = scope.launch {
            val calls = launch(Dispatchers.IO) {
                CellularSession(appContext, api, cred, _state) { error ->
                    if (generation == connectorGeneration) {
                        _state.update { it.copy(cellularError = error) }
                    }
                }.run()
            }
            try {
                loop.run(this)
            } finally {
                calls.cancel()
            }
        }
    }

    /** Answers the generation that nothing runs in yet. */
    @Synchronized
    private fun stopConnector(): Long {
        val generation = ++connectorGeneration
        screenSession.release()
        CellularCalls.stop()
        activeJob?.cancel()
        activeJob = null
        loopJob?.cancel()
        loopJob = null
        ScreenService.current()?.overlay?.clear()
        _state.update {
            it.copy(
                activeBotLabel = null,
                consentPending = false,
                connectionStatus = ConnectorLoop.ConnectionStatus.Stopped,
            )
        }
        if (::appContext.isInitialized && ScreenService.current() != null) {
            ScreenNotices.showStatus(appContext, _state.value.paused, null)
        }
        return generation
    }

    private suspend fun checkForUpdates() = withContext(Dispatchers.IO) {
        try {
            val response = ConnectorHttp.request(
                "GET",
                "https://api.github.com/repos/${CompanionUpdates.REPOSITORY}/releases/tags/companion",
            )
            if (!response.isSuccessful) return@withContext
            val obj = ConnectorApi.wireJson.parseToJsonElement(response.body).jsonObject
            val release = CompanionUpdates.Release(
                tag = obj.getValue("tag_name").jsonPrimitive.content,
                draft = obj.getValue("draft").jsonPrimitive.content.toBooleanStrict(),
                prerelease = obj.getValue("prerelease").jsonPrimitive.content.toBooleanStrict(),
                assetNames = obj.getValue("assets").jsonArray.mapNotNull { it.jsonObject["name"]?.jsonPrimitive?.content },
                title = obj["name"]?.jsonPrimitive?.content,
            )
            CompanionUpdates.select(listOf(release), BuildConfig.VERSION_NAME)?.let { update ->
                _state.update { it.copy(updateAvailable = update) }
            }
        } catch (_: Exception) {
            // Update checks are best-effort and never interrupt the app.
        }
    }
}
