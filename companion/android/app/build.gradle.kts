import org.gradle.api.GradleException
import org.gradle.api.artifacts.result.ResolvedComponentResult
import java.io.File
import java.util.zip.ZipFile
import javax.xml.parsers.DocumentBuilderFactory

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
}

val companionVersionCode = providers.gradleProperty("drover.versionCode").orElse("2536").map { raw ->
    val value = raw.trim().toIntOrNull()
        ?: throw GradleException("drover.versionCode must be an integer.")
    if (value < 1) throw GradleException("drover.versionCode must be positive.")
    value
}

val companionVersionName = providers.gradleProperty("drover.versionName").orElse("0.1.0").map { raw ->
    val value = raw.trim()
    if (value.isEmpty()) throw GradleException("drover.versionName must not be blank.")
    value
}

android {
    namespace = "com.forresttechnologies.drover.companion"
    compileSdk = libs.versions.compileSdk.get().toInt()

    defaultConfig {
        // The app identity follows the main React Native app, with .companion appended.
        applicationId = "ai.droverhand.client.companion"
        minSdk = libs.versions.minSdk.get().toInt()
        targetSdk = libs.versions.targetSdk.get().toInt()
        versionCode = companionVersionCode.get()
        versionName = companionVersionName.get()
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
        }
    }

    packaging {
        resources {
            excludes += setOf(
                "META-INF/LICENSE*",
                "META-INF/NOTICE*",
                "META-INF/AL2.0",
                "META-INF/LGPL2.1",
            )
        }
    }

    lint {
        abortOnError = true
        warningsAsErrors = false
        checkReleaseBuilds = false
    }
}

dependencies {
    implementation(project(":core"))
    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.kotlinx.serialization.json)

    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.annotation)

    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.ui.graphics)
    implementation(libs.androidx.compose.ui.tooling.preview)
    implementation(libs.androidx.compose.material3)
    debugImplementation(libs.androidx.compose.ui.tooling)

    implementation(libs.shizuku.api)
    implementation(libs.shizuku.provider)

    testImplementation(libs.testng)
}

tasks.register("verifyLicenses") {
    group = "verification"
    description = "Verify resolved Maven POM licenses against licenses/allowed.json."
    doLast {
        val repoRoot = rootProject.projectDir.parentFile.parentFile
        val allowedFile = File(repoRoot, "licenses/allowed.json")
        val allowedLicenses = Regex("\"([^\"]+)\"")
            .findAll(allowedFile.readText())
            .map { it.groupValues[1] }
            .toSet()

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
        for (configName in listOf(
            "debugRuntimeClasspath",
            "debugUnitTestRuntimeClasspath",
            "releaseRuntimeClasspath",
        )) {
            val config = configurations.findByName(configName) ?: continue
            val components: Set<ResolvedComponentResult> = config.incoming.resolutionResult.allComponents
            val moduleIds = components.mapNotNull { it.id as? org.gradle.api.artifacts.component.ModuleComponentIdentifier }
            val pomQuery = dependencies.createArtifactResolutionQuery()
                .forComponents(moduleIds)
                .withArtifacts(MavenModule::class.java, MavenPomArtifact::class.java)
                .execute()

            for (result in pomQuery.resolvedComponents) {
                val id = result.id.displayName
                if (inspected.containsKey(id)) continue
                val pomFiles = result.getArtifacts(MavenPomArtifact::class.java)
                    .filterIsInstance<org.gradle.api.artifacts.result.ResolvedArtifactResult>()
                    .map { it.file }
                val licensesFound = pomFiles.flatMap { extractLicensesWithParents(it) }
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

        logger.lifecycle("Checked ${inspected.size} resolved Android Companion Maven artifacts against ${allowedFile.name}.")
        if (unapproved.isNotEmpty()) {
            throw GradleException("Unapproved Maven POM licenses:\n" + unapproved.joinToString("\n") { " - $it" })
        }
    }
}

tasks.register("verifyReleaseApk") {
    group = "verification"
    description = "Refuse an APK that carries OkHttp or its MPL-2.0 Public Suffix List data."
    dependsOn("assembleRelease")
    doLast {
        val apk = layout.buildDirectory.file("outputs/apk/release/app-release-unsigned.apk").get().asFile
        if (!apk.isFile) throw GradleException("The unsigned release APK was not built.")
        ZipFile(apk).use { zip ->
            val names = zip.entries().asSequence().map { it.name }.toList()
            val forbidden = names.filter {
                it.startsWith("okhttp3/") || it.contains("publicsuffix", ignoreCase = true)
            }
            if (forbidden.isNotEmpty()) {
                throw GradleException(
                    "The release APK carries OkHttp or Public Suffix List data: " + forbidden.joinToString(", "),
                )
            }
            if (!names.contains("AndroidManifest.xml") || names.none { it.startsWith("classes") && it.endsWith(".dex") }) {
                throw GradleException("The release APK is missing its manifest or dex.")
            }
        }
        logger.lifecycle("Checked the release APK for MPL-covered public suffix data.")
    }
}
