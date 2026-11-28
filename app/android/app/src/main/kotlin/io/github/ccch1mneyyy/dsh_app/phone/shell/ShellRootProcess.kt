package io.github.ccch1mneyyy.dsh_app.phone.shell

import android.os.Bundle
import io.github.ccch1mneyyy.dsh_app.phone.background.Bundles
import java.io.Closeable
import java.io.IOException
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import java.util.concurrent.atomic.AtomicBoolean

/** A shell-only root helper on private pipes, never the background-display protocol. */
internal class ShellRootProcess(private val process: Process) : Closeable {
    private val closed = AtomicBoolean(false)
    private val startup = Executors.newSingleThreadExecutor { task ->
        Thread(task, "dsh-shell-root-start").apply { isDaemon = true }
    }

    init {
        // Authorization managers may print here. Drain without retaining or logging their output.
        Thread({
            runCatching {
                val bytes = ByteArray(4096)
                while (process.errorStream.read(bytes) >= 0) { }
            }
        }, "dsh-shell-root-stderr").apply { isDaemon = true; start() }
    }

    fun alive(): Boolean = !closed.get() && process.isAlive

    /** Only the fixed helper may start before command confirmation; user code is not sent here. */
    fun awaitReady(timeoutMs: Long, wanted: () -> Boolean): String? {
        val deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(timeoutMs.coerceAtLeast(0))
        val ready = try {
            startup.submit<Unit> { ShellWire.sync(process.inputStream) }
        } catch (_: java.util.concurrent.RejectedExecutionException) {
            return if (wanted()) "rootStartFailed" else "cancelled"
        }
        try {
            while (true) {
                if (!wanted()) return "cancelled"
                if (!alive()) return "rootStartFailed"
                val remaining = deadline - System.nanoTime()
                if (remaining <= 0) return "rootTimeout"
                try {
                    ready.get(minOf(remaining, TimeUnit.MILLISECONDS.toNanos(100)), TimeUnit.NANOSECONDS)
                    return if (!wanted()) "cancelled" else if (alive()) null else "rootStartFailed"
                } catch (_: TimeoutException) {
                    // A bounded wait keeps cancellation responsive during the manager's prompt.
                }
            }
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
            return "cancelled"
        } catch (_: Exception) {
            return if (wanted()) "rootStartFailed" else "cancelled"
        } finally {
            if (!ready.isDone) ready.cancel(true)
            startup.shutdownNow()
        }
    }

    fun link(): ShellLink = ShellLink("root", { request: Bundle ->
        ShellWire.write(process.outputStream, Bundles.marshal(request))
        Bundles.unmarshal(ShellWire.read(process.inputStream) ?: throw IOException("transportLost"))
    }, ::alive, ::close)

    override fun close() {
        if (!closed.compareAndSet(false, true)) return
        startup.shutdownNow()
        // stdin EOF makes AndroidShellMain destroy its owned job. Killing su alone is insufficient
        // when the root manager owns the helper; no stream closure may block the calling UI thread.
        Thread({
            runCatching { process.outputStream.close() }
            runCatching { process.destroyForcibly() }
            runCatching { process.inputStream.close() }
            runCatching { process.errorStream.close() }
        }, "dsh-shell-root-close").apply { isDaemon = true; start() }
    }
}

/** Only trusted APK paths enter the su startup string; arbitrary commands use ShellHost later. */
internal fun shellRootCommand(source: String, splits: List<String>): List<String> {
    val paths = listOf(source) + splits
    require(paths.all { it.startsWith('/') && '\u0000' !in it && ':' !in it })
    val classpath = paths.joinToString(":")
    val quoted = "'" + classpath.replace("'", "'\\''") + "'"
    return listOf("su", "-c", "CLASSPATH=$quoted exec /system/bin/app_process /system/bin " +
        "io.github.ccch1mneyyy.dsh_app.phone.shell.AndroidShellMain")
}
