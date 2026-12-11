plugins {
    id("com.android.application")
}

// Set by the GitHub Actions build from repository secrets (or in ~/.gradle/gradle.properties)
val zettleClientId: String = providers.environmentVariable("ZETTLE_CLIENT_ID")
    .orElse(providers.gradleProperty("zettle.clientId")).orElse("MISSING-CLIENT-ID").get()
val zettleRedirectUrl = "bossbeurs://zettle/callback"
val zettleVersion = "2.52.1"

android {
    namespace = "nl.boss.beurs.kassa"
    compileSdk = 36

    defaultConfig {
        applicationId = "nl.boss.beurs.kassa"
        minSdk = 26
        targetSdk = 36
        versionCode = (providers.environmentVariable("GITHUB_RUN_NUMBER").orElse("1").get()).toInt()
        versionName = "1.0." + providers.environmentVariable("GITHUB_RUN_NUMBER").orElse("0").get()
        buildConfigField("String", "ZETTLE_CLIENT_ID", "\"$zettleClientId\"")
        buildConfigField("String", "ZETTLE_REDIRECT_URL", "\"$zettleRedirectUrl\"")
        manifestPlaceholders["redirectScheme"] = "bossbeurs"
        manifestPlaceholders["redirectHost"] = "zettle"
    }

    // Fixed signing key in the repo, so a new APK installs over the old one (keeps the Zettle login).
    // Only for this sideloaded club app - not a Play Store key.
    signingConfigs {
        create("kassa") {
            storeFile = file("kassa-signing.keystore")
            storePassword = "***REMOVED***"
            keyAlias = "kassa"
            keyPassword = "***REMOVED***"
        }
    }
    buildTypes {
        getByName("debug") { signingConfig = signingConfigs.getByName("kassa") }
        getByName("release") {
            isMinifyEnabled = false
            signingConfig = signingConfigs.getByName("kassa")
        }
    }

    buildFeatures {
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    packaging {
        resources {
            excludes += "META-INF/*.kotlin_module"
            excludes += "META-INF/versions/9/OSGI-INF/MANIFEST.MF"
        }
    }
}

dependencies {
    implementation("com.zettle.sdk:core:$zettleVersion")
    implementation("com.zettle.sdk.feature.cardreader:ui:$zettleVersion")
    implementation("androidx.activity:activity-ktx:1.9.3")
    implementation("androidx.lifecycle:lifecycle-process:2.8.7")
}
