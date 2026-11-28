package io.github.ccch1mneyyy.dsh_app.phone.shell

import java.util.concurrent.TimeUnit

/** Explicit setup owns su; command calls can only reuse the channel that setup published. */
internal class ShellRootBackend(
    private val command: () -> List<String>,
    private val onChanged: () -> Unit,
    private val launch: (List<String>) -> ShellRootProcess = { ShellRootProcess(ProcessBuilder(it).start()) },
) {
    private val guard = Any()
    private var generation = 0L
    private var starting = false
    private var pending: ShellRootProcess? = null
    private var channel: ShellLink? = null

    /** No process launch, authorization request or transport work here. */
    fun current(wanted: () -> Boolean): ShellConnection {
        var stale: ShellLink? = null
        val result = synchronized(guard) {
            if (!wanted()) return ShellConnection(errorCode = "cancelled")
            val current = channel
            if (current != null && current.alive()) ShellConnection(current)
            else {
                stale = current
                channel = null
                ShellConnection(errorCode = "rootNotConnected")
            }
        }
        stale?.close()
        return result
    }

    /** Called only by the settings page's explicit connection action, never by execute(). */
    fun start(wanted: () -> Boolean): ShellConnection {
        val ticket = synchronized(guard) {
            if (!wanted()) return ShellConnection(errorCode = "cancelled")
            channel?.takeIf { it.alive() }?.let { return ShellConnection(it) }
            if (starting) return ShellConnection(errorCode = "busy")
            starting = true
            generation
        }
        val deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(START_TIMEOUT_MS)
        var process: ShellRootProcess? = null
        var candidate: ShellLink? = null
        var published = false
        fun accepted(): Boolean = synchronized(guard) { generation == ticket && wanted() }
        try {
            if (!accepted()) return ShellConnection(errorCode = "cancelled")
            val child = launch(command())
            process = child
            val registered = synchronized(guard) {
                if (generation != ticket || !wanted()) false
                else { pending = child; true }
            }
            if (!registered) return ShellConnection(errorCode = "cancelled")
            val remaining = TimeUnit.NANOSECONDS.toMillis(deadline - System.nanoTime())
            if (remaining <= 0) return ShellConnection(errorCode = "rootTimeout")
            child.awaitReady(remaining, ::accepted)?.let { return ShellConnection(errorCode = it) }
            candidate = child.link()
            if (!candidate.probe()) return ShellConnection(errorCode = "identityChanged")
            return synchronized(guard) {
                if (generation != ticket || !wanted()) ShellConnection(errorCode = "cancelled")
                else {
                    channel = candidate
                    published = true
                    ShellConnection(candidate)
                }
            }
        } catch (error: Exception) {
            if (error is InterruptedException) Thread.currentThread().interrupt()
            return ShellConnection(errorCode = if (error is InterruptedException || Thread.currentThread().isInterrupted ||
                    !accepted()) "cancelled" else "rootStartFailed")
        } finally {
            synchronized(guard) {
                if (pending === process) pending = null
                starting = false
            }
            if (!published) { candidate?.close(); process?.close() }
            onChanged()
        }
    }

    fun disconnect() {
        val closing = synchronized(guard) {
            ++generation
            (pending to channel).also { pending = null; channel = null }
        }
        closing.first?.close()
        closing.second?.close()
        onChanged()
    }

    private companion object { const val START_TIMEOUT_MS = 30_000L }
}
