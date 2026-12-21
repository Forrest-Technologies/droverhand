import org.gradle.api.DefaultTask
import org.gradle.api.GradleException
import org.gradle.api.artifacts.result.ResolvedComponentResult
import org.gradle.api.file.DirectoryProperty
import org.gradle.api.tasks.Input
import org.gradle.api.tasks.InputFile
import org.gradle.api.tasks.InputFiles
import org.gradle.api.tasks.Optional
import org.gradle.api.tasks.OutputDirectory
import org.gradle.api.tasks.OutputFile
import org.gradle.api.tasks.PathSensitive
import org.gradle.api.tasks.PathSensitivity
import org.gradle.api.tasks.TaskAction
import org.gradle.process.ExecOperations
import java.io.File
import java.util.Properties
import javax.inject.Inject
import javax.xml.parsers.DocumentBuilderFactory

plugins {
    alias(libs.plugins.android.application)
}

val debugApplicationId = "com.forresttechnologies.drover.client.dev"
val releaseApplicationId = "ai.droverhand.client"

val useMetroDevServer = providers.gradleProperty("drover.useMetro")
    .map { it.equals("true", ignoreCase = true) }
    .orElse(false)

val liveTransport = providers.gradleProperty("drover.liveTransport")
    .map { it.equals("true", ignoreCase = true) }
    .orElse(false)

val droverVersionCode = providers.gradleProperty("drover.versionCode").orElse("1").map { raw ->
    val value = raw.trim().toIntOrNull()
        ?: throw GradleException("drover.versionCode must be an integer.")
    if (value < 1) {
        throw GradleException("drover.versionCode must be a positive integer.")
    }
    value
}

val droverVersionName = providers.gradleProperty("drover.versionName").orElse("0.1.0-react-dev").map { raw ->
    val value = raw.trim()
    if (value.isEmpty()) {
        throw GradleException("drover.versionName must not be blank.")
    }
    value
}

data class UploadSigning(
    val storeFile: File,
    val storePassword: String,
    val keyAlias: String,
    val keyPassword: String,
    val storeType: String,
)

fun firstNonBlank(vararg values: String?): String? =
    values.firstOrNull { !it.isNullOrBlank() }?.trim()

fun loadKeystoreProperties(): Map<String, String> {
    val file = rootProject.file("keystore.properties")
    if (!file.isFile) {
        return emptyMap()
    }
    val loaded = Properties()
    file.inputStream().use { loaded.load(it) }
    return loaded.entries.associate { it.key.toString() to it.value.toString() }
}

fun resolveUploadSigning(): UploadSigning? {
    val fileProperties = loadKeystoreProperties()
    fun setting(propertyName: String, envName: String): String? = firstNonBlank(
        providers.gradleProperty(propertyName).orNull,
        providers.environmentVariable(envName).orNull,
        fileProperties[propertyName],
    )

    val storeFilePath = setting("drover.upload.storeFile", "DROVER_UPLOAD_STORE_FILE")
    val storePassword = setting("drover.upload.storePassword", "DROVER_UPLOAD_STORE_PASSWORD")
    val keyAlias = setting("drover.upload.keyAlias", "DROVER_UPLOAD_KEY_ALIAS")
    val keyPassword = setting("drover.upload.keyPassword", "DROVER_UPLOAD_KEY_PASSWORD")
    val storeType = setting("drover.upload.storeType", "DROVER_UPLOAD_STORE_TYPE") ?: "PKCS12"
    val supplied = listOf(storeFilePath, storePassword, keyAlias, keyPassword)
    if (supplied.all { it == null }) {
        return null
    }
    if (supplied.any { it == null }) {
        throw GradleException(
            "Upload signing is incomplete. Set drover.upload.storeFile, drover.upload.storePassword, " +
                "drover.upload.keyAlias, and drover.upload.keyPassword together, or omit all of them " +
                "for an unsigned release bundle.",
        )
    }
    val storeFile = rootProject.file(storeFilePath!!)
    if (!storeFile.isFile) {
        throw GradleException("Upload keystore was not found at the configured path.")
    }
    return UploadSigning(
        storeFile = storeFile,
        storePassword = storePassword!!,
        keyAlias = keyAlias!!,
        keyPassword = keyPassword!!,
        storeType = storeType,
    )
}

val uploadSigning = resolveUploadSigning()

val pushConfigEnvironmentPrefix = "DROVER_ANDROID_PUSH_"
val pushConfigFields = listOf(
    "expoProjectId" to "PUSH_EXPO_PROJECT_ID",
    "firebaseAppId" to "PUSH_FIREBASE_APP_ID",
    "firebaseApiKey" to "PUSH_FIREBASE_API_KEY",
    "firebaseProjectId" to "PUSH_FIREBASE_PROJECT_ID",
    "firebaseSenderId" to "PUSH_FIREBASE_SENDER_ID",
)

/**
 * Release push is opt-in. The rules live in tools/android_push_config.py, which is
 * the only reader of DROVER_ANDROID_PUSH_* and the gitignored push.properties file.
 * It is not run when neither exists, so a default build needs no extra tooling.
 * Returns null when push stays unconfigured; a partial or malformed set fails the build.
 */
fun resolvePushConfig(): Map<String, String>? {
    val supplied = rootProject.file("push.properties").isFile ||
        System.getenv().keys.any { it.startsWith(pushConfigEnvironmentPrefix) }
    if (!supplied) {
        return null
    }
    val pythonBinary = System.getenv("PYTHON_BINARY")?.takeIf { it.isNotBlank() } ?: "python3"
    val process = try {
        ProcessBuilder(
            pythonBinary,
            File(rootProject.projectDir, "tools/android_push_config.py").absolutePath,
            "--gradle",
        ).directory(rootProject.projectDir).start()
    } catch (ex: java.io.IOException) {
        throw GradleException(
            "Android release push configuration was supplied, but $pythonBinary could not run. " +
                "Install Python 3 or set PYTHON_BINARY.",
            ex,
        )
    }
    val output = process.inputStream.bufferedReader().readText()
    val errors = process.errorStream.bufferedReader().readText()
    if (process.waitFor() != 0) {
        throw GradleException("Android release push configuration is invalid. ${errors.trim()}")
    }
    val values = output.lineSequence()
        .filter { "=" in it }
        .associate { it.substringBefore("=").trim() to it.substringAfter("=").trim() }
    if (values["configured"] != "true") {
        return null
    }
    return pushConfigFields.associate { (key, _) ->
        key to (values[key] ?: throw GradleException("Android push configuration tool omitted $key."))
    }
}

val releasePushConfig = resolvePushConfig()
logger.lifecycle(
    "Android release push is " + if (releasePushConfig != null) "configured." else "not configured.",
)

abstract class BundleAndroidJsTask @Inject constructor(
    private val execOperations: ExecOperations,
) : DefaultTask() {
    @get:Input
    abstract val entryFile: org.gradle.api.provider.Property<String>

    @get:InputFile
    @get:PathSensitive(PathSensitivity.RELATIVE)
    abstract val bundleScript: org.gradle.api.file.RegularFileProperty

    @get:InputFiles
    @get:PathSensitive(PathSensitivity.RELATIVE)
    abstract val sourceFiles: org.gradle.api.file.ConfigurableFileCollection

    @get:OutputDirectory
    abstract val outputAssetsDir: DirectoryProperty

    @get:OutputFile
    abstract val packagesFile: org.gradle.api.file.RegularFileProperty

    @TaskAction
    fun run() {
        val outDir = outputAssetsDir.get().asFile
        outDir.mkdirs()
        val bundleOut = File(outDir, "index.android.bundle")
        val packagesOut = packagesFile.get().asFile
        packagesOut.parentFile.mkdirs()
        val clientDir = bundleScript.get().asFile.parentFile
        val nodeBinary = System.getenv("NODE_BINARY")?.takeIf { it.isNotBlank() } ?: "node"
        execOperations.exec {
            workingDir = clientDir
            commandLine(
                nodeBinary,
                bundleScript.get().asFile.absolutePath,
                "android",
                "--entry",
                entryFile.get(),
                "--out",
                bundleOut.absolutePath,
                "--packages-out",
                packagesOut.absolutePath,
            )
        }
    }
}

abstract class PackageAndroidNoticesTask @Inject constructor(
    private val execOperations: ExecOperations,
) : DefaultTask() {
    @get:Input
    abstract val versionName: org.gradle.api.provider.Property<String>

    @get:Input
    abstract val versionCode: org.gradle.api.provider.Property<Int>

    @get:InputFile
    @get:PathSensitive(PathSensitivity.RELATIVE)
    abstract val packagesFile: org.gradle.api.file.RegularFileProperty

    @get:InputFiles
    @get:PathSensitive(PathSensitivity.RELATIVE)
    abstract val noticeInputs: org.gradle.api.file.ConfigurableFileCollection

    @get:OutputDirectory
    abstract val outputAssetsDir: DirectoryProperty

    @get:Optional
    @get:OutputFile
    abstract val sbomFile: org.gradle.api.file.RegularFileProperty

    @TaskAction
    fun run() {
        val outDir = outputAssetsDir.get().asFile
        outDir.mkdirs()
        val androidDir = project.rootProject.projectDir
        val script = File(androidDir, "tools/package-notices.py")
        val pythonBinary = System.getenv("PYTHON_BINARY")?.takeIf { it.isNotBlank() } ?: "python3"
        val command = mutableListOf(
            pythonBinary,
            script.absolutePath,
            "--version-name",
            versionName.get(),
            "--version-code",
            versionCode.get().toString(),
            "--js-packages",
            packagesFile.get().asFile.absolutePath,
            "--assets-dir",
            outDir.absolutePath,
        )
        if (sbomFile.isPresent) {
            val sbom = sbomFile.get().asFile
            sbom.parentFile.mkdirs()
            command += listOf("--sbom-out", sbom.absolutePath)
        }
        execOperations.exec {
            workingDir = androidDir
            commandLine(command)
        }
    }
}

val clientRootDir = rootProject.projectDir.parentFile
val androidJsSources = files(
    fileTree(clientRootDir) {
        include(
            "index.android.js",
            "babel.config.js",
            "package.json",
            "package-lock.json",
            "src/**/*.ts",
            "src/**/*.tsx",
            "assets/**/*.json",
        )
        exclude("node_modules/**", "dist/**", "android/**")
    },
    File(clientRootDir.parentFile, "licenses/allowed.json"),
)

android {
    namespace = "com.forresttechnologies.drover.react"
    compileSdk = libs.versions.compileSdk.get().toInt()
    buildToolsVersion = libs.versions.buildTools.get()

    ndkVersion = libs.versions.ndk.get()

    defaultConfig {
        applicationId = debugApplicationId
        manifestPlaceholders["shareEnabled"] = liveTransport.get().toString()
        minSdk = libs.versions.minSdk.get().toInt()
        targetSdk = libs.versions.targetSdk.get().toInt()
        versionCode = droverVersionCode.get()
        versionName = droverVersionName.get()

        buildConfigField("boolean", "USE_METRO_DEV_SERVER", useMetroDevServer.get().toString())
        buildConfigField("boolean", "LIVE_TRANSPORT", liveTransport.get().toString())
        buildConfigField("boolean", "FIXTURE_TRANSPORT_ENABLED", (!liveTransport.get()).toString())
        // Push stays unconfigured unless the release build type opts in below.
        pushConfigFields.forEach { (_, name) -> buildConfigField("String", name, "\"\"") }

        externalNativeBuild {
            cmake {
                arguments += listOf(
                    "-DPROJECT_BUILD_DIR=${layout.buildDirectory.get().asFile}",
                    "-DPROJECT_ROOT_DIR=${rootProject.projectDir}",
                    "-DREACT_ANDROID_DIR=${File(clientRootDir, "node_modules/react-native/ReactAndroid")}",
                    "-DANDROID_STL=c++_shared",
                    "-DANDROID_SUPPORT_FLEXIBLE_PAGE_SIZES=ON",
                )
            }
        }
    }

    buildFeatures {
        buildConfig = true
        prefab = true
    }

    externalNativeBuild {
        cmake {
            path = file("src/main/jni/CMakeLists.txt")
        }
    }

    signingConfigs {
        if (uploadSigning != null) {
            create("upload") {
                storeFile = uploadSigning.storeFile
                storePassword = uploadSigning.storePassword
                keyAlias = uploadSigning.keyAlias
                keyPassword = uploadSigning.keyPassword
                storeType = uploadSigning.storeType
            }
        }
    }

    buildTypes {
        debug {
            isMinifyEnabled = false
        }
        release {
            isMinifyEnabled = false
            isDebuggable = false
            manifestPlaceholders["shareEnabled"] = "true"
            // Play / private internal testing always talks to a live server.
            // Debug keeps the labeled sample unless -Pdrover.liveTransport=true.
            buildConfigField("boolean", "USE_METRO_DEV_SERVER", "false")
            buildConfigField("boolean", "LIVE_TRANSPORT", "true")
            buildConfigField("boolean", "FIXTURE_TRANSPORT_ENABLED", "false")
            // Opt-in release push values. Debug never receives them.
            releasePushConfig?.let { config ->
                pushConfigFields.forEach { (key, name) ->
                    buildConfigField("String", name, "\"${config.getValue(key)}\"")
                }
            }
            // AGP signs release with the debug key unless this is set. Unsigned
            // checks stay unsigned; a configured upload key is the only other path.
            signingConfig = if (uploadSigning != null) {
                signingConfigs.getByName("upload")
            } else {
                null
            }
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    sourceSets {
        getByName("main") {
            res.directories.add("../../../assets/brandkit/03-platforms/android/res")
        }
    }

    androidResources {
        noCompress += listOf("bundle")
    }

    packaging {
        jniLibs {
            pickFirsts += setOf(
                "**/libfbjni.so",
                "**/libreactnative.so",
                "**/libjsi.so",
                "**/libc++_shared.so",
                "**/libhermesvm.so",
                "**/libhermestooling.so",
            )
            excludes += setOf(
                "**/libjsc.so",
                "**/libjsctooling.so",
            )
        }
    }

    testOptions {
        unitTests.all {
            it.useTestNG()
        }
    }
}

androidComponents {
    onVariants(selector().all()) { variant ->
        if (variant.buildType == "release") {
            variant.applicationId.set(releaseApplicationId)
        }
        val variantName = variant.name.replaceFirstChar { it.uppercaseChar() }
        val bundleTask = tasks.register<BundleAndroidJsTask>("bundle${variantName}AndroidJs") {
            group = "drover"
            description = "Bundles client/index.android.js for the ${variant.name} variant and checks JS licenses against licenses/allowed.json."
            entryFile.set("index.android.js")
            bundleScript.set(File(clientRootDir, "bundle.cjs"))
            sourceFiles.from(androidJsSources)
            outputAssetsDir.set(layout.buildDirectory.dir("generated/drover-js-assets/${variant.name}"))
            packagesFile.set(layout.buildDirectory.file("generated/drover-js-packages/${variant.name}/packages.json"))
        }
        variant.sources.assets?.addGeneratedSourceDirectory(
            bundleTask,
            BundleAndroidJsTask::outputAssetsDir,
        )
        val noticesTask = tasks.register<PackageAndroidNoticesTask>("package${variantName}AndroidNotices") {
            group = "drover"
            description = "Packages third-party notices for the ${variant.name} variant from the audit inventory."
            dependsOn(bundleTask)
            versionName.set(droverVersionName)
            versionCode.set(droverVersionCode)
            packagesFile.set(bundleTask.flatMap { it.packagesFile })
            noticeInputs.from(
                configurations.named("releaseRuntimeClasspath"),
                File(rootProject.projectDir, "notices"),
                File(rootProject.projectDir, "../audit"),
                File(rootProject.projectDir, "audit"),
                File(rootProject.projectDir, "tools/package-notices.py"),
                File(rootProject.projectDir, "tools/android_release.py"),
            )
            outputAssetsDir.set(layout.buildDirectory.dir("generated/drover-notices/${variant.name}"))
            if (variant.buildType == "release") {
                sbomFile.set(
                    layout.buildDirectory.file(
                        "outputs/sbom/drover-android-${droverVersionName.get()}-${droverVersionCode.get()}.cdx.json",
                    ),
                )
            }
        }
        variant.sources.assets?.addGeneratedSourceDirectory(
            noticesTask,
            PackageAndroidNoticesTask::outputAssetsDir,
        )
    }
}

tasks.register<Exec>("preflightAndroidDistribution") {
    group = "verification"
    description = "Fail-closed distribution preflight. Unsigned local assembleRelease and bundleRelease stay available."
    dependsOn("assembleRelease", "bundleRelease")
    val androidDir = rootProject.projectDir
    val pythonBinary = System.getenv("PYTHON_BINARY")?.takeIf { it.isNotBlank() } ?: "python3"
    val versionName = droverVersionName.get()
    val versionCode = droverVersionCode.get().toString()
    workingDir = androidDir
    commandLine(
        pythonBinary,
        File(androidDir, "tools/preflight-distribution.py").absolutePath,
        "--apk",
        File(androidDir, "app/build/outputs/apk/release/app-release-unsigned.apk").absolutePath,
        "--aab",
        File(androidDir, "app/build/outputs/bundle/release/app-release.aab").absolutePath,
        "--sbom",
        File(androidDir, "app/build/outputs/sbom/drover-android-$versionName-$versionCode.cdx.json").absolutePath,
        "--version-code",
        versionCode,
        "--version-name",
        versionName,
        "--require-unsigned",
    )
}

dependencies {
    implementation(libs.react.android)
    implementation(libs.hermes.android)
    implementation(libs.androidx.activity.ktx)
    implementation(libs.androidx.appcompat)
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.window)
    implementation(libs.okhttp)
    implementation(libs.firebase.messaging)

    testImplementation(libs.testng)
}

tasks.register("verifyAndroidDependencyLicenses") {
    group = "verification"
    description = "Checks Maven POM licenses (including parent POMs) for resolved Android runtime and unit-test dependencies against licenses/allowed.json."
    doLast {
        val strictMode = providers.gradleProperty("drover.strictLicenses")
            .map { it.equals("true", ignoreCase = true) }
            .getOrElse(false)
        val allowedFile = File(clientRootDir.parentFile, "licenses/allowed.json")
        val allowedLicenses = Regex("\"([^\"]+)\"")
            .findAll(allowedFile.readText())
            .map { it.groupValues[1] }
            .toSet()

        // Transitive ReactAndroid/Fresco artifact whose 1.4.0 tag includes legacy BSD-3-Clause + PATENTS terms.
        // Tracked for maintainer review under #1836; never added to licenses/allowed.json.
        val pendingIssue1836Review = mapOf(
            "com.parse.bolts:bolts-tasks:1.4.0" to "BSD-3-Clause + Facebook PATENTS v2 (transitive via Fresco in react-android; pending #1836 review)",
        )

        // firebase-messaging is Apache-2.0, but its Google Play services and two Firebase interop
        // dependencies declare the Android Software Development Kit License, which is not on
        // licenses/allowed.json. Recorded for maintainer review under #1856; never added to the allowlist.
        val pendingIssue1856License = "Android Software Development Kit License"
        val pendingIssue1856Groups = listOf("com.google.android.gms:", "com.google.firebase:")

        fun normalizeLicense(raw: String): String? {
            val value = raw.trim().lowercase()
            return when {
                value.contains("apache") && value.contains("2") -> "Apache-2.0"
                value == "apache-2.0" || value == "the apache software license, version 2.0" -> "Apache-2.0"
                value == "mit" || value == "mit license" || value.contains("the mit license") -> "MIT"
                value.contains("bsd 3") || value.contains("bsd-3") || value.contains("3-clause bsd") -> "BSD-3-Clause"
                value.contains("bsd 2") || value.contains("bsd-2") || value.contains("2-clause bsd") -> "BSD-2-Clause"
                value == "isc" || value == "isc license" -> "ISC"
                else -> null
            }
        }

        val docFactory = DocumentBuilderFactory.newInstance()

        fun resolvePomFile(group: String, name: String, version: String): File? {
            val id = org.gradle.internal.component.external.model.DefaultModuleComponentIdentifier.newId(
                org.gradle.api.internal.artifacts.DefaultModuleIdentifier.newId(group, name),
                version,
            )
            val query = dependencies.createArtifactResolutionQuery()
                .forComponents(listOf(id))
                .withArtifacts(MavenModule::class.java, MavenPomArtifact::class.java)
                .execute()
            return query.resolvedComponents
                .flatMap { it.getArtifacts(MavenPomArtifact::class.java) }
                .filterIsInstance<org.gradle.api.artifacts.result.ResolvedArtifactResult>()
                .map { it.file }
                .firstOrNull()
        }

        fun extractLicensesWithParents(pom: File, depth: Int = 0): List<String> {
            if (depth > 5) return emptyList()
            val doc = docFactory.newDocumentBuilder().parse(pom)
            val found = mutableListOf<String>()
            val nodes = doc.getElementsByTagName("license")
            for (i in 0 until nodes.length) {
                val children = nodes.item(i).childNodes
                for (j in 0 until children.length) {
                    val child = children.item(j)
                    if (child.nodeName == "name" && !child.textContent.isNullOrBlank()) {
                        found.add(child.textContent.trim())
                    }
                }
            }
            if (found.isNotEmpty()) return found
            val parentNodes = doc.getElementsByTagName("parent")
            if (parentNodes.length == 0) return emptyList()
            val children = parentNodes.item(0).childNodes
            var pGroup: String? = null
            var pArtifact: String? = null
            var pVersion: String? = null
            for (i in 0 until children.length) {
                val child = children.item(i)
                when (child.nodeName) {
                    "groupId" -> pGroup = child.textContent?.trim()
                    "artifactId" -> pArtifact = child.textContent?.trim()
                    "version" -> pVersion = child.textContent?.trim()
                }
            }
            if (pGroup != null && pArtifact != null && pVersion != null) {
                val parentPom = resolvePomFile(pGroup, pArtifact, pVersion)
                if (parentPom != null) return extractLicensesWithParents(parentPom, depth + 1)
            }
            return emptyList()
        }

        val inspected = linkedMapOf<String, String>()
        val unapproved = mutableListOf<String>()
        val pendingReview = mutableListOf<String>()

        for (configName in listOf("debugRuntimeClasspath", "debugUnitTestRuntimeClasspath")) {
            val config = configurations.getByName(configName)
            val components: Set<ResolvedComponentResult> = config.incoming.resolutionResult.allComponents
            val moduleIds = components.mapNotNull { it.id as? org.gradle.api.artifacts.component.ModuleComponentIdentifier }
            val pomQuery = dependencies.createArtifactResolutionQuery()
                .forComponents(moduleIds)
                .withArtifacts(MavenModule::class.java, MavenPomArtifact::class.java)
                .execute()

            for (result in pomQuery.resolvedComponents) {
                val id = result.id.displayName
                if (inspected.containsKey(id)) continue
                val pendingReason = pendingIssue1836Review[id]
                if (pendingReason != null) {
                    inspected[id] = pendingReason
                    pendingReview.add("$id -> $pendingReason")
                    continue
                }
                val pomFiles = result.getArtifacts(MavenPomArtifact::class.java)
                    .filterIsInstance<org.gradle.api.artifacts.result.ResolvedArtifactResult>()
                    .map { it.file }
                val licensesFound = pomFiles.flatMap { extractLicensesWithParents(it) }
                if (licensesFound.contains(pendingIssue1856License) && pendingIssue1856Groups.any { id.startsWith(it) }) {
                    val reason = "$pendingIssue1856License (Google Play services dependency of firebase-messaging; pending #1856 review)"
                    inspected[id] = reason
                    pendingReview.add("$id -> $reason")
                    continue
                }
                val normalized = licensesFound.mapNotNull(::normalizeLicense).filter { it in allowedLicenses }
                if (normalized.isNotEmpty()) {
                    inspected[id] = normalized.distinct().joinToString(", ")
                } else {
                    val label = if (licensesFound.isEmpty()) "(missing POM license)" else licensesFound.joinToString(", ")
                    inspected[id] = label
                    unapproved.add("$id -> $label")
                }
            }
        }

        logger.lifecycle("Checked ${inspected.size} resolved Android Maven artifacts against ${allowedFile.name}.")
        if (pendingReview.isNotEmpty()) {
            logger.warn(
                "Pending maintainer license review (#1836, #1856):\n" + pendingReview.joinToString("\n") { " - $it" },
            )
        }
        if (unapproved.isNotEmpty() || (strictMode && pendingReview.isNotEmpty())) {
            val combined = unapproved + if (strictMode) pendingReview else emptyList()
            throw GradleException(
                "Unapproved or pending Maven POM licenses:\n" + combined.joinToString("\n") { " - $it" },
            )
        }
    }
}
