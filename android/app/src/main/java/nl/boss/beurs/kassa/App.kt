package nl.boss.beurs.kassa

import android.app.Application
import androidx.lifecycle.ProcessLifecycleOwner
import com.zettle.sdk.ZettleSDK
import com.zettle.sdk.ZettleSDKLifecycle
import com.zettle.sdk.config
import com.zettle.sdk.feature.cardreader.ui.CardReaderFeature

/** Starts the Zettle Payments SDK once for the whole app. */
class App : Application() {
    override fun onCreate() {
        super.onCreate()
        val cfg = config(this) {
            isDevMode = false
            auth {
                clientId = BuildConfig.ZETTLE_CLIENT_ID
                redirectUrl = BuildConfig.ZETTLE_REDIRECT_URL
            }
            addFeature(CardReaderFeature)
        }
        val sdk = ZettleSDK.configure(cfg)
        ProcessLifecycleOwner.get().lifecycle.addObserver(ZettleSDKLifecycle())
        sdk.start()
    }
}
