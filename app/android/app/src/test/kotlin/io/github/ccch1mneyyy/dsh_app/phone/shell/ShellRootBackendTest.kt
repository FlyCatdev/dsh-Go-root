package io.github.ccch1mneyyy.dsh_app.phone.shell

import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import org.junit.Assert.*
import org.junit.Test

class ShellRootBackendTest {
    private class Child : Process() {
        val destroyed = CountDownLatch(1)
        override fun getInputStream(): InputStream = ByteArrayInputStream(ShellWire.magic)
        override fun getOutputStream(): OutputStream = ByteArrayOutputStream()
        override fun getErrorStream(): InputStream = ByteArrayInputStream(byteArrayOf())
        override fun isAlive(): Boolean = destroyed.count != 0L
        override fun waitFor(): Int { destroyed.await(); return 0 }
        override fun exitValue(): Int = if (isAlive()) throw IllegalThreadStateException() else 0
        override fun destroy() { destroyForcibly() }
        override fun destroyForcibly(): Process { destroyed.countDown(); return this }
    }

    @Test fun currentStatusAndDisconnectNeverLaunchSu() {
        val commands = AtomicInteger()
        val launches = AtomicInteger()
        val backend = ShellRootBackend({ commands.incrementAndGet(); listOf("su", "-c", "trusted") }, {}, {
            launches.incrementAndGet(); throw IOException("not expected")
        })
        repeat(3) { assertEquals("rootNotConnected", backend.current { true }.errorCode) }
        assertEquals("cancelled", backend.current { false }.errorCode)
        backend.disconnect()
        assertEquals(0, commands.get())
        assertEquals(0, launches.get())
    }

    @Test fun cancelledSetupDoesNotAdmitASpawn() {
        val launches = AtomicInteger()
        val backend = ShellRootBackend({ listOf("su", "-c", "trusted") }, {}, {
            launches.incrementAndGet(); throw IOException("not expected")
        })
        assertEquals("cancelled", backend.start { false }.errorCode)
        assertEquals(0, launches.get())
    }

    @Test fun failedExplicitSetupDoesNotRetryDuringExecutionLookup() {
        val launches = AtomicInteger()
        val backend = ShellRootBackend({ listOf("su", "-c", "trusted") }, {}, {
            launches.incrementAndGet(); throw IOException("sensitive manager output")
        })
        assertEquals("rootStartFailed", backend.start { true }.errorCode)
        repeat(3) { assertEquals("rootNotConnected", backend.current { true }.errorCode) }
        assertEquals(1, launches.get())
        // A new explicit user action may try again; it is not an automatic command retry.
        assertEquals("rootStartFailed", backend.start { true }.errorCode)
        assertEquals(2, launches.get())
    }

    @Test fun disconnectClosesLateSpawnAndCannotPublishIt() {
        val spawning = CountDownLatch(1)
        val release = CountDownLatch(1)
        val child = Child()
        val backend = ShellRootBackend({ listOf("su", "-c", "trusted") }, {}, {
            spawning.countDown()
            check(release.await(2, TimeUnit.SECONDS))
            ShellRootProcess(child)
        })
        val worker = Executors.newSingleThreadExecutor()
        try {
            val result = worker.submit<ShellConnection> { backend.start { true } }
            assertTrue(spawning.await(1, TimeUnit.SECONDS))
            assertEquals("busy", backend.start { true }.errorCode)
            backend.disconnect()
            release.countDown()
            assertEquals("cancelled", result.get(2, TimeUnit.SECONDS).errorCode)
            assertTrue(child.destroyed.await(1, TimeUnit.SECONDS))
            assertEquals("rootNotConnected", backend.current { true }.errorCode)
        } finally {
            release.countDown()
            backend.disconnect()
            worker.shutdownNow()
        }
    }
}
