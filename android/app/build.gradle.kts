plugins {
    id("com.android.application")
}

android {
    namespace = "com.tradebridge.mt5"
    compileSdk = 35

    buildFeatures {
        buildConfig = true
    }

    defaultConfig {
        applicationId = "com.tradebridge.mt5"
        minSdk = 26
        targetSdk = 35
        versionCode = 6
        versionName = "2.2.2"
    }

    flavorDimensions += "mode"
    productFlavors {
        create("bridge") {
            dimension = "mode"
            applicationId = "com.tradebridge.mt5"
            buildConfigField("boolean", "ALERTS_ONLY", "false")
            manifestPlaceholders["appLabel"] = "Trade Bridge"
        }
        create("alerts") {
            dimension = "mode"
            applicationId = "com.tradebridge.alerts"
            buildConfigField("boolean", "ALERTS_ONLY", "true")
            manifestPlaceholders["appLabel"] = "Trade Alerts"
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
}
