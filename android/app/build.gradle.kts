import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "it.ateam.fcmarket"
    compileSdk = 35

    defaultConfig {
        applicationId = "it.ateam.fcmarket"
        minSdk = 26
        targetSdk = 35
        versionCode = 170
        versionName = "1.9.62"
    }

    // Chiave di rilascio dedicata (dalla 1.6.1; prima era la chiave di debug, che Play Protect segnala).
    // keystore.properties e keystore/ restano solo in locale: non pubblicarli e tenerne una copia di sicurezza,
    // senza la stessa chiave le app installate non accettano più gli aggiornamenti.
    val keystoreProps = Properties().apply {
        val f = rootProject.file("keystore.properties")
        if (f.exists()) f.inputStream().use { load(it) }
    }
    signingConfigs {
        create("release") {
            if (keystoreProps.isNotEmpty()) {
                storeFile = rootProject.file(keystoreProps.getProperty("storeFile"))
                storePassword = keystoreProps.getProperty("storePassword")
                keyAlias = keystoreProps.getProperty("keyAlias")
                keyPassword = keystoreProps.getProperty("keyPassword")
                enableV1Signing = true
                enableV2Signing = true
                enableV3Signing = true
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            isDebuggable = false
            signingConfig = if (keystoreProps.isNotEmpty()) signingConfigs.getByName("release")
                else throw GradleException("Manca android/keystore.properties: serve la chiave di rilascio")
        }
    }
    dependenciesInfo {
        // blocco dipendenze cifrato per Google: inutile fuori dal Play Store
        includeInApk = false
        includeInBundle = false
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
}

dependencies {
    // la scheda Club ha centinaia di carte: senza lista virtuale, disegnarle tutte blocca l'app
    implementation("androidx.recyclerview:recyclerview:1.4.0")
}

// Pubblica APK + JSON versione nella cartella Share sincronizzata con Mega (come Vespera Control).
val apkShareDir = file("C:/WORK/ESA/Share/pub/Pubblici")

tasks.register<Copy>("publishReleaseApkToShare") {
    from(layout.buildDirectory.file("outputs/apk/release/app-release.apk"))
    into(apkShareDir)
    rename { "ATeamFCMarket.apk" }
    val publishedVersion = android.defaultConfig.versionName
    val publishedCode = android.defaultConfig.versionCode
    doFirst { apkShareDir.mkdirs() }
    doLast {
        File(apkShareDir, "fc27market-version.json").writeText("""
            {
              "name": "ATeamFCMarket",
              "version": "$publishedVersion",
              "versionCode": $publishedCode,
              "apk": "ATeamFCMarket.apk",
              "source": "mega"
            }
        """.trimIndent() + "\n", Charsets.UTF_8)
        // copia anche in dist/ per l'installazione manuale
        val dist = rootProject.file("../dist").apply { mkdirs() }
        File(apkShareDir, "ATeamFCMarket.apk").copyTo(File(dist, "ATeamFCMarket.apk"), overwrite = true)
        // e nel kit per l'installazione manuale (cartella Mega A-Team FC Market\APK)
        File(apkShareDir, "ATeamFCMarket.apk").copyTo(File(apkShareDir, "A-Team FC Market/APK/ATeamFCMarket.apk"), overwrite = true)
        // avviso Telegram della nuova versione (tramite il server remoto, vedi server/notify_release.py)
        val notifier = rootProject.file("../server/notify_release.py").absolutePath
        ProcessBuilder("py", "-3", notifier, "app", publishedVersion.toString()).inheritIO().start().waitFor()
    }
}

afterEvaluate {
    tasks.named("assembleRelease").configure { finalizedBy("publishReleaseApkToShare") }
}
