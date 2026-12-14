package nl.boss.beurs.kassa

import android.app.Activity
import android.app.ActivityManager
import android.app.Application
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.os.Process

/**
 * Restarts the app in a fresh process: the same as closing and opening it by hand, which is what
 * brings back a card reader that won't connect any more (the Zettle SDK starts clean).
 * Runs in its own small process (":restart", see AndroidManifest.xml), kills the old app process and
 * opens the Kassa again.
 */
class RestartActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val oldPid = intent.getIntExtra(EXTRA_PID, -1)
        if (oldPid > 0 && oldPid != Process.myPid()) Process.killProcess(oldPid)
        startActivity(Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK)
            .putExtra(MainActivity.EXTRA_OPEN_READER, intent.getBooleanExtra(MainActivity.EXTRA_OPEN_READER, false)))
        finish()
        Runtime.getRuntime().exit(0)
    }

    companion object {
        private const val EXTRA_PID = "pid"
        private const val PROCESS_SUFFIX = ":restart"

        /** Restart the whole app; with [openReader] the card reader settings open once it is back. */
        fun restart(from: Activity, openReader: Boolean) {
            from.startActivity(Intent(from, RestartActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                .putExtra(EXTRA_PID, Process.myPid())
                .putExtra(MainActivity.EXTRA_OPEN_READER, openReader))
            from.finish()
            Runtime.getRuntime().exit(0)
        }

        fun isRestartProcess(ctx: Context): Boolean {
            val name = if (Build.VERSION.SDK_INT >= 28) Application.getProcessName() else {
                val pid = Process.myPid()
                (ctx.getSystemService(Context.ACTIVITY_SERVICE) as ActivityManager)
                    .runningAppProcesses?.firstOrNull { it.pid == pid }?.processName
            }
            return name?.endsWith(PROCESS_SUFFIX) == true
        }
    }
}
