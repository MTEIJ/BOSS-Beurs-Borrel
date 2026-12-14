package nl.boss.beurs.kassa

import android.app.Application
import com.zettle.sdk.ZettleSDK
import com.zettle.sdk.config
import com.zettle.sdk.feature.cardreader.ui.CardReaderFeature

/** Starts the Zettle Payments SDK once for the whole app. */
class App : Application() {
    override fun onCreate() {
        super.onCreate()
        if (RestartActivity.isRestartProcess(this)) return   // the tiny restart helper needs no SDK
        val cfg = config(this) {
            isDevMode = false
            auth {
                clientId = BuildConfig.ZETTLE_CLIENT_ID
                redirectUrl = BuildConfig.ZETTLE_REDIRECT_URL
            }
            addFeature(CardReaderFeature)
        }
        val sdk = ZettleSDK.configure(cfg)
        // The SDK runs for as long as the app does. It used to be stopped and started again with
        // ZettleSDKLifecycle each time the app went to the background (screen off, update prompt,
        // another app on top). After such a stop/start the card reader could drop and refuse to
        // connect again until the app was restarted. The tablet is a dedicated till, so we keep the
        // SDK (and its reader connection) running instead.
        sdk.start()
    }
}
