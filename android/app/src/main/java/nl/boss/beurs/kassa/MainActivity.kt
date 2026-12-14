package nl.boss.beurs.kassa

import android.annotation.SuppressLint
import android.app.Activity
import android.content.Context
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.View
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager
import android.net.Uri
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import com.zettle.sdk.ZettleSDK
import com.zettle.sdk.core.auth.User
import com.zettle.sdk.feature.cardreader.payment.TransactionReference
import com.zettle.sdk.feature.cardreader.ui.CardReaderAction
import com.zettle.sdk.feature.cardreader.ui.payment.CardPaymentResult
import com.zettle.sdk.features.charge
import com.zettle.sdk.features.show
import com.zettle.sdk.ui.ZettleResult
import com.zettle.sdk.ui.zettleResult
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

/**
 * Full-screen WebView showing the till page (/pos) served by the beurs laptop.
 * The page calls window.Kassa.charge(cents, reference); this activity runs the
 * Zettle card payment and reports back with window.kassaResult({...}).
 */
class MainActivity : ComponentActivity() {

    companion object {
        /** Set by RestartActivity after "Reconnect card reader": open the card reader settings once back. */
        const val EXTRA_OPEN_READER = "openReader"
    }

    private lateinit var web: WebView

    /** Newer app version found on GitHub (installed at start-up, or from the menu while open). */
    @Volatile private var available: Updater.Release? = null
    @Volatile private var installing = false
    private val handler = Handler(Looper.getMainLooper())
    private val periodicCheck = object : Runnable {
        override fun run() { checkUpdate(installNow = false); handler.postDelayed(this, 30 * 60 * 1000L) }
    }

    private fun checkUpdate(installNow: Boolean) = thread {
        val r = Updater.latest()
        if (!Updater.newer(r)) return@thread
        available = r
        if (installNow && pendingReference == null) installUpdate(r!!)
        else sendToPage("window.kassaUpdate && window.kassaUpdate(${JSONObject.quote(r!!.versionName)})")
    }

    private fun installUpdate(r: Updater.Release) {
        if (installing) return
        installing = true
        showUpdating(r.versionName)
        thread {
            try {
                Updater.install(this, r) { pct -> sendToPage("window.setP && setP($pct)") }
                sendToPage("window.setP && setP(100)")
                // Android installs it and restarts the app; if nothing happens, offer a way back
                handler.postDelayed({ sendToPage("window.stuck && stuck()") }, 90_000)
            } catch (e: Exception) {
                sendToPage("window.failed && failed(${JSONObject.quote(e.message ?: e.toString())})")
            } finally {
                installing = false
            }
        }
    }

    /** Full screen while the app updates itself: version, download progress, then "installing". */
    private fun showUpdating(version: String) {
        val html = """
            <!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
            <style>body{background:#12070a;color:#f6ecee;font-family:"Segoe UI",system-ui,sans-serif;display:grid;place-items:center;min-height:90vh;margin:0}
            .b{width:min(520px,90vw);padding:24px}h1{font-family:Georgia,serif;margin:0 0 6px;font-size:30px}p{color:#b79aa1;font-size:17px}
            .bar{height:12px;background:#26121a;margin:18px 0 10px}.f{height:12px;width:0;background:#2fd47a;transition:width .2s}
            #t{color:#f6ecee;font-weight:600}button{margin-top:16px;font-size:19px;padding:14px 22px;border:0;background:#7b1f2d;color:#fff;font-weight:600}</style></head><body><div class="b">
            <h1>Updating the Kassa app</h1>
            <p>From ${BuildConfig.VERSION_NAME} to <b style="color:#f6ecee">$version</b>. Don't close the app.</p>
            <div class="bar"><div class="f" id="f"></div></div>
            <div id="t">Downloading…</div>
            <button id="c" hidden onclick="Kassa.reload()">Continue without updating</button>
            <script>
            function setP(p){ if(p<0){document.getElementById('t').textContent='Downloading…';return}
              document.getElementById('f').style.width=p+'%';
              document.getElementById('t').textContent = p>=100 ? 'Installing… the app restarts by itself.' : 'Downloading… '+p+'%'; }
            function failed(e){ document.getElementById('t').textContent='Update failed: '+e; document.getElementById('c').hidden=false; }
            function stuck(){ document.getElementById('t').textContent='The update did not finish.'; document.getElementById('c').hidden=false; }
            </script></div></body></html>""".trimIndent()
        runOnUiThread {
            setupShown = false
            updateShown = true
            stopOfflineRetry()
            web.stopLoading()
            web.loadDataWithBaseURL("about:blank", html, "text/html", "utf-8", null)
        }
    }
    private var pendingReference: String? = null

    /** Page currently shown (set on the UI thread, read by the JavaScript bridge thread). */
    @Volatile private var currentUrl: String = "about:blank"

    private fun origin(url: String?): String {
        val u = Uri.parse(url ?: return "")
        return "${u.scheme}://${u.host}:${if (u.port == -1) (if (u.scheme == "https") 443 else 80) else u.port}"
    }

    /** Only the configured laptop may use the payment bridge. */
    private fun trusted(): Boolean {
        val server = prefs.getString("server", null) ?: return false
        return origin(currentUrl) == origin(server)
    }

    /** The local setup page (about:blank) may only set the laptop address. */
    @Volatile private var setupShown = false
    private fun onSetupPage(): Boolean = setupShown

    /** Open the Kassa page of the laptop (leaves the setup and offline pages). */
    private fun openServer(server: String) {
        setupShown = false
        updateShown = false
        stopOfflineRetry()
        web.loadUrl("$server/pos")
    }

    // ---------- laptop offline: own screen instead of the Cloudflare / WebView error page ----------
    @Volatile private var offlineShown = false
    @Volatile private var updateShown = false        // the update screen stays until the app restarts
    private val offlineRetry = object : Runnable {
        override fun run() {
            if (!offlineShown) return
            val server = prefs.getString("server", null) ?: return
            thread {
                val up = reachable(server)
                runOnUiThread {
                    if (!offlineShown) return@runOnUiThread
                    if (up) openServer(server) else handler.postDelayed(this, 5000)
                }
            }
        }
    }

    private fun stopOfflineRetry() {
        offlineShown = false
        handler.removeCallbacks(offlineRetry)
    }

    /** True when the beurs program answers. Cloudflare answers 502/521/522/523/524/530 when the laptop is
     *  off or BOSS Beurs is not running; a redirect to the Cloudflare login still counts as reachable. */
    private fun reachable(server: String): Boolean = try {
        val c = URL("$server/api/state?history=false").openConnection() as HttpURLConnection
        c.instanceFollowRedirects = false
        c.connectTimeout = 4000
        c.readTimeout = 4000
        CookieManager.getInstance().getCookie(server)?.let { c.setRequestProperty("Cookie", it) }
        val code = c.responseCode
        c.disconnect()
        code in 200..499
    } catch (e: Exception) {
        false
    }

    private fun showOffline(detail: String) {
        if (updateShown) return
        val server = prefs.getString("server", "") ?: ""
        val html = """
            <!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
            <style>body{background:#12070a;color:#f6ecee;font-family:"Segoe UI",system-ui,sans-serif;display:grid;place-items:center;min-height:90vh;margin:0}
            .b{max-width:560px;padding:24px}h1{font-family:Georgia,serif;margin:0 0 8px;font-size:32px}p{color:#b79aa1;font-size:17px;line-height:1.45}
            .s{color:#f3c969;font-weight:700}small{color:#7d666b}
            button{margin:14px 10px 0 0;font-size:19px;padding:14px 22px;border:0;background:#7b1f2d;color:#fff;font-weight:600}button.n{background:#3a2329}</style></head><body><div class="b">
            <h1>Laptop offline</h1>
            <p>The Kassa can't reach the beurs laptop. Check that the laptop is on, has internet, and that the BOSS Beurs window is open.</p>
            <p class="s" id="t">Trying again automatically…</p>
            <button onclick="Kassa.reload()">Try now</button><button class="n" onclick="Kassa.changeServer()">Change laptop address</button>
            <p><small>${server.replace("<", "&lt;")} · ${detail.replace("<", "&lt;")} · Kassa app ${BuildConfig.VERSION_NAME}</small></p>
            </div></body></html>""".trimIndent()
        runOnUiThread {
            setupShown = false
            web.stopLoading()
            web.loadDataWithBaseURL("about:blank", html, "text/html", "utf-8", null)
            handler.removeCallbacks(offlineRetry)
            offlineShown = true
            handler.postDelayed(offlineRetry, 5000)
        }
    }

    private val prefs by lazy { getSharedPreferences("kassa", Context.MODE_PRIVATE) }

    private val paymentLauncher = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { res ->
        val ref = pendingReference ?: ""
        pendingReference = null
        val out = JSONObject().put("reference", ref)
        val data = res.data
        if (res.resultCode != Activity.RESULT_OK || data == null) {
            out.put("status", "cancelled")
        } else {
            when (val zr = data.zettleResult()) {
                is ZettleResult.Completed<*> -> {
                    val done: CardPaymentResult.Completed = CardReaderAction.fromPaymentResult(zr)
                    val p = done.payload
                    out.put("status", "completed")
                        .put("amount", p.amount)
                        .put("zettleReference", p.reference?.id ?: ref)
                    // no card details (masked card number etc.) leave the payment SDK
                }
                is ZettleResult.Failed -> out.put("status", "failed").put("reason", zr.reason.toString())
                is ZettleResult.Cancelled -> out.put("status", "cancelled")
                else -> out.put("status", "failed").put("reason", "unknown result")
            }
        }
        sendToPage("window.kassaResult && window.kassaResult($out)")
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        web = WebView(this)
        setContentView(web)
        goFullscreen()

        web.settings.javaScriptEnabled = true
        web.settings.domStorageEnabled = true
        web.settings.mediaPlaybackRequiresUserGesture = false
        web.webChromeClient = WebChromeClient()
        web.webViewClient = object : WebViewClient() {
            override fun onPageStarted(view: WebView, url: String?, favicon: android.graphics.Bitmap?) {
                currentUrl = url ?: "about:blank"
            }

            // stay on the laptop's pages; never open other sites inside the till
            override fun shouldOverrideUrlLoading(view: WebView, req: WebResourceRequest): Boolean {
                val server = prefs.getString("server", null) ?: return true
                // the Cloudflare Access login page may be shown; the payment bridge stays laptop-only (trusted())
                val u = req.url
                if (u.scheme == "https" && (u.host ?: "").endsWith(".cloudflareaccess.com")) return false
                return origin(u.toString()) != origin(server)
            }

            override fun onReceivedError(view: WebView, req: WebResourceRequest, err: WebResourceError) {
                if (req.isForMainFrame) showOffline(err.description?.toString() ?: "no connection")
            }

            // Cloudflare's own error page (laptop off / program not running) -> our offline screen
            override fun onReceivedHttpError(view: WebView, req: WebResourceRequest, res: WebResourceResponse) {
                if (req.isForMainFrame && res.statusCode >= 500 && !onSetupPage())
                    showOffline("error ${res.statusCode}")
            }
        }
        web.addJavascriptInterface(Bridge(), "Kassa")

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() { if (web.canGoBack()) web.goBack() }
        })

        // first start after an update: say so
        val last = prefs.getString("lastVersion", null)
        if (last != null && last != BuildConfig.VERSION_NAME)
            Toast.makeText(this, "Kassa app updated to ${BuildConfig.VERSION_NAME} (was $last)", Toast.LENGTH_LONG).show()
        prefs.edit().putString("lastVersion", BuildConfig.VERSION_NAME).apply()

        val server = prefs.getString("server", null)
        if (server.isNullOrBlank()) showSetup(null) else openServer(server)

        if (savedInstanceState == null && intent?.getBooleanExtra(EXTRA_OPEN_READER, false) == true) openReaderWhenLoggedIn(tries = 20)
        checkUpdate(installNow = true)                  // newest version straight away when the app starts
        handler.postDelayed(periodicCheck, 30 * 60 * 1000L)
    }

    /** After a reconnect restart: open the card reader settings as soon as the Zettle login is restored
     *  (it is loaded again in the new process). Gives up after ~10 s, e.g. when nobody is logged in. */
    private fun openReaderWhenLoggedIn(tries: Int) {
        handler.postDelayed({
            if (isFinishing || isDestroyed) return@postDelayed
            if (ZettleSDK.instance?.authState?.value is User.AuthState.LoggedIn)
                startActivity(CardReaderAction.Settings.show(this))
            else if (tries > 1) openReaderWhenLoggedIn(tries - 1)
        }, 500)
    }

    override fun onDestroy() {
        handler.removeCallbacks(periodicCheck)
        handler.removeCallbacks(offlineRetry)
        super.onDestroy()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) goFullscreen()
    }

    private fun goFullscreen() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            window.insetsController?.let {
                it.hide(WindowInsets.Type.statusBars() or WindowInsets.Type.navigationBars())
                it.systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            }
        } else {
            @Suppress("DEPRECATION")
            window.decorView.systemUiVisibility = (View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY or View.SYSTEM_UI_FLAG_FULLSCREEN
                    or View.SYSTEM_UI_FLAG_HIDE_NAVIGATION or View.SYSTEM_UI_FLAG_LAYOUT_STABLE)
        }
    }

    private fun sendToPage(js: String) = runOnUiThread { web.evaluateJavascript(js, null) }

    private fun showSetup(error: String?) {
        stopOfflineRetry()
        val current = prefs.getString("server", "") ?: ""
        val html = """
            <!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
            <style>body{background:#12070a;color:#f6ecee;font-family:"Segoe UI",system-ui,sans-serif;display:grid;place-items:center;min-height:90vh;margin:0}
            .b{max-width:560px;padding:24px}h1{font-family:Georgia,serif;margin:0 0 8px}input{width:100%;font-size:22px;padding:12px;border:1px solid rgba(255,255,255,.18);background:#0d0507;color:#f6ecee;box-sizing:border-box}
            button{margin-top:14px;font-size:20px;padding:14px 24px;border:0;background:#1f8f55;color:#fff;font-weight:800}button.n{background:#3a2329}
            .e{color:#ffd3d9;background:rgba(255,77,94,.15);border:1px solid rgba(255,77,94,.6);padding:10px 12px;margin:12px 0}p{color:#b79aa1}</style></head><body><div class="b">
            <h1>BOSS Beurs · Kassa</h1>
            ${if (error != null) "<div class='e'>${error.replace("<", "&lt;")}</div>" else ""}
            <p>Address of the beurs laptop: the private link from the setup page, or the laptop on the same Wi-Fi. For example <b>https://kassa.example.nl</b> or <b>http://192.168.0.124:8000</b></p>
            <input id="s" value="${current.replace("\"", "")}" placeholder="https://kassa.example.nl" inputmode="url">
            <button onclick="this.textContent='Connecting…';this.disabled=true;Kassa.setServer(document.getElementById('s').value)">Connect</button>
            ${if (current.isNotBlank()) "<button class=\"n\" onclick=\"Kassa.reload()\">Try again</button>" else ""}
            <p style="font-size:12px">Kassa app ${BuildConfig.VERSION_NAME}</p>
            </div></body></html>""".trimIndent()
        runOnUiThread {
            setupShown = true
            web.stopLoading()
            web.loadDataWithBaseURL("about:blank", html, "text/html", "utf-8", null)
        }
    }

    /**
     * "kassa.example.nl" -> https://kassa.example.nl (private link through Cloudflare)
     * "192.168.0.124"       -> http://192.168.0.124:8000 (laptop on the same Wi-Fi)
     */
    private fun normalizeServer(input: String): String {
        var u = input.trim().trimEnd('/')
        if (u.isEmpty()) return u
        val hostPart = u.substringAfter("://").substringBefore('/').substringBefore(':')
        val local = hostPart == "localhost" || !hostPart.contains('.') ||
                Regex("^\\d{1,3}(\\.\\d{1,3}){3}$").matches(hostPart) || hostPart.endsWith(".local")
        if (!u.startsWith("http://") && !u.startsWith("https://")) u = (if (local) "http://" else "https://") + u
        val hasPort = Regex(":\\d+$").containsMatchIn(u.substringAfter("://").substringBefore('/'))
        if (u.startsWith("http://") && local && !hasPort) u = "$u:8000"
        return u
    }

    /** Called from JavaScript on the till page. */
    inner class Bridge {
        @JavascriptInterface fun isApp(): Boolean = true
        @JavascriptInterface fun version(): String = BuildConfig.VERSION_NAME

        /** Version name of a newer app on GitHub, or "" when this one is the newest. */
        @JavascriptInterface fun updateAvailable(): String = available?.versionName ?: ""

        @JavascriptInterface fun updateNow() {
            val r = available ?: return
            if (trusted() && pendingReference == null) installUpdate(r)
        }

        @JavascriptInterface fun isLoggedIn(): Boolean =
            trusted() && ZettleSDK.instance?.authState?.value is User.AuthState.LoggedIn

        @JavascriptInterface fun login() = runOnUiThread { if (trusted()) ZettleSDK.instance?.login(this@MainActivity) }

        @JavascriptInterface fun logout() = runOnUiThread { if (trusted()) ZettleSDK.instance?.logout() }

        /** Card reader dropped and won't connect again: restart the app (the Zettle SDK starts
         *  clean, like closing and opening the app) and open the card reader settings. Never during a
         *  payment or an update. The page keeps the order and the PIN in localStorage. */
        @JavascriptInterface fun reconnectReader() = runOnUiThread {
            if (trusted() && pendingReference == null && !installing) RestartActivity.restart(this@MainActivity, openReader = true)
        }

        @JavascriptInterface fun readerSettings() = runOnUiThread {
            if (trusted()) startActivity(CardReaderAction.Settings.show(this@MainActivity))
        }

        /** amountCents in the account currency; reference must be unique per payment (max 128 chars). */
        @JavascriptInterface fun charge(amountCents: Long, reference: String) = runOnUiThread {
            if (!trusted() || amountCents <= 0 || reference.isBlank() || reference.length > 128) return@runOnUiThread
            if (pendingReference != null) {
                sendToPage("window.kassaResult && window.kassaResult(${JSONObject().put("status", "failed").put("reason", "another payment is still running").put("reference", reference)})")
                return@runOnUiThread
            }
            pendingReference = reference
            val intent = CardReaderAction.Payment(
                reference = TransactionReference.Builder(reference).build(),
                amount = amountCents,
                tippingConfiguration = null,
                enableInstallments = false,
            ).charge(this@MainActivity)
            paymentLauncher.launch(intent)
        }

        @JavascriptInterface fun setServer(url: String) {
            if (!onSetupPage()) return     // only from the built-in setup page
            val u = normalizeServer(url)
            prefs.edit().putString("server", u).apply()
            runOnUiThread { openServer(u) }
        }

        @JavascriptInterface fun reload() = runOnUiThread {
            val s = prefs.getString("server", "")
            if (s.isNullOrBlank()) showSetup(null) else openServer(s)
        }

        @JavascriptInterface fun changeServer() = showSetup(null)
    }
}
