plugins {
    alias(libs.plugins.kotlin.jvm)
    alias(libs.plugins.kotlin.serialization)
}

kotlin {
    jvmToolchain(17)
}

dependencies {
    implementation(libs.kotlinx.coroutines.core)
    implementation(libs.websocket)
    implementation(libs.kotlinx.serialization.json)

    testImplementation(libs.testng)
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(libs.okhttp.mockwebserver)
}

tasks.withType<Test>().configureEach {
    useTestNG()
    testLogging {
        events("passed", "skipped", "failed")
        showStandardStreams = false
    }
}
