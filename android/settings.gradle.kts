pluginManagement {
    repositories {
        google()
        maven { url = uri("https://maven-central.storage-download.googleapis.com/maven2") }
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        maven { url = uri("https://maven-central.storage-download.googleapis.com/maven2") }
        mavenCentral()
        // The Zettle Payments SDK is only published on GitHub Packages, which needs a token
        // with the read:packages scope (GitHub secret ZETTLE_PACKAGES_TOKEN in the build).
        maven {
            url = uri("https://maven.pkg.github.com/iZettle/sdk-android")
            credentials {
                username = providers.environmentVariable("GITHUB_ACTOR").orElse("token").get()
                password = providers.environmentVariable("ZETTLE_PACKAGES_TOKEN")
                    .orElse(providers.gradleProperty("zettle.packagesToken")).orElse("").get()
            }
        }
    }
}

rootProject.name = "BOSS Beurs Kassa"
include(":app")
