pluginManagement {
    repositories {
        google {
            content {
                includeGroupByRegex("com\\.android.*")
                includeGroupByRegex("com\\.google.*")
                includeGroupByRegex("androidx.*")
            }
        }
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        maven {
            url = uri("https://repo.reactnative.dev/maven2")
            content {
                includeGroupByRegex("com\\.facebook\\.react.*")
                includeGroupByRegex("com\\.facebook\\.hermes.*")
            }
        }
        mavenCentral {
            content {
                excludeGroup("org.webkit")
            }
        }
        google {
            content {
                excludeGroup("org.webkit")
                excludeGroup("com.facebook.react")
                excludeGroup("com.facebook.hermes")
            }
        }
    }
}

rootProject.name = "DroverAndroid"
include(":app")
