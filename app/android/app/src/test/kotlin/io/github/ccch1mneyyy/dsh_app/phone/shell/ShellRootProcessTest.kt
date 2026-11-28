package io.github.ccch1mneyyy.dsh_app.phone.shell

import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.InputStream
import java.io.OutputStream
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import org.junit.Assert.*
import org.junit.Test

class ShellRootProcessTest {
    private class WaitingInput : InputStream() {
        val reading = CountDownLatch(1)
        private val released = CountDownLatch(1)
        override fun read(): Int {
            reading.countDown()
            released.await()
            return -1
        }
        override fun close() { released.countDown() }
    }

    private class Child(private val input: InputStream) : Process() {
        val killed = CountDownLatch(1)
        val closes = AtomicInteger()
        val destroys = AtomicInteger()
        val ownershipClosedBeforeDestroy = AtomicBoolean(false)
        val writes = ByteArrayOutputStream()
        private val running = AtomicBoolean(true)
        private val output = object : OutputStream() {
            override fun write(value: Int) { writes.write(value) }
            override fun close() { closes.incrementAndGet() }
        }
        override fun getInputStream(): InputStream = input
        override fun getOutputStream(): OutputStream = output
        override fun getErrorStream(): InputStream = ByteArrayInputStream(byteArrayOf())
        override fun isAlive(): Boolean = running.get()
        override fun waitFor(): Int { killed.await(); return 0 }
        override fun exitValue(): Int = if (running.get()) throw IllegalThreadStateException() else 0
        override fun destroy() { destroyForcibly() }
        override fun destroyForcibly(): Process {
            destroys.incrementAndGet()
            ownershipClosedBeforeDestroy.set(closes.get() == 1)
            running.set(false)
            input.close()
            killed.countDown()
            return this
        }
    }

    @Test fun startupContainsOnlyQuotedApkClasspathAndTrustedHelper() {
        val result = shellRootCommand("/app/my 'base.apk", listOf("/app/split one.apk"))
        assertEquals(listOf("su", "-c"), result.take(2))
        assertEquals("CLASSPATH='/app/my '\\''base.apk:/app/split one.apk' exec /system/bin/app_process /system/bin " +
            "io.github.ccch1mneyyy.dsh_app.phone.shell.AndroidShellMain", result[2])
    }

    @Test fun invalidClasspathCannotBecomeStartupSyntax() {
        for (path in listOf("", "relative.apk", "/app/evil\u0000.apk", "/app/first:second.apk")) {
            try {
                shellRootCommand(path, emptyList())
                fail("accepted invalid APK path")
            } catch (_: IllegalArgumentException) { }
        }
    }

    @Test fun readinessAcceptsBoundedManagerPreambleWithoutSendingUserCode() {
        val child = Child(ByteArrayInputStream("manager banner\n".toByteArray() + ShellWire.magic))
        val helper = ShellRootProcess(child)
        try {
            assertNull(helper.awaitReady(1000) { true })
            assertEquals(0, child.writes.size())
            assertTrue(helper.alive())
        } finally { helper.close() }
        assertTrue(child.killed.await(1, TimeUnit.SECONDS))
    }

    @Test fun eofAndOversizedPreambleFailInitialization() {
        for (bytes in listOf(byteArrayOf(), ByteArray(4096) { 'x'.code.toByte() })) {
            val child = Child(ByteArrayInputStream(bytes))
            val helper = ShellRootProcess(child)
            try { assertEquals("rootStartFailed", helper.awaitReady(1000) { true }) }
            finally { helper.close() }
            assertTrue(child.killed.await(1, TimeUnit.SECONDS))
            assertEquals(0, child.writes.size())
        }
    }

    @Test fun pendingAuthorizationHasADeadline() {
        val child = Child(WaitingInput())
        val helper = ShellRootProcess(child)
        try { assertEquals("rootTimeout", helper.awaitReady(20) { true }) }
        finally { helper.close() }
        assertTrue(child.killed.await(1, TimeUnit.SECONDS))
    }

    @Test fun cancellationDuringManagerPromptDoesNotWaitForTheStartupDeadline() {
        val input = WaitingInput()
        val child = Child(input)
        val helper = ShellRootProcess(child)
        val wanted = AtomicBoolean(true)
        val caller = Executors.newSingleThreadExecutor()
        try {
            val result = caller.submit<String?> { helper.awaitReady(30_000, wanted::get) }
            assertTrue(input.reading.await(1, TimeUnit.SECONDS))
            wanted.set(false)
            assertEquals("cancelled", result.get(1, TimeUnit.SECONDS))
            assertEquals(0, child.writes.size())
        } finally {
            helper.close()
            caller.shutdownNow()
        }
        assertTrue(child.killed.await(1, TimeUnit.SECONDS))
    }

    @Test fun interruptedAuthorizationRestoresTheCallerInterrupt() {
        val child = Child(WaitingInput())
        val helper = ShellRootProcess(child)
        try {
            Thread.currentThread().interrupt()
            assertEquals("cancelled", helper.awaitReady(1000) { true })
            assertTrue(Thread.currentThread().isInterrupted)
        } finally {
            Thread.interrupted()
            helper.close()
        }
        assertTrue(child.killed.await(1, TimeUnit.SECONDS))
    }

    @Test fun closedStartupReturnsStableCancellationRatherThanLeakingExecutorFailure() {
        val child = Child(ByteArrayInputStream(ShellWire.magic))
        val helper = ShellRootProcess(child)
        helper.close()
        assertEquals("cancelled", helper.awaitReady(1000) { false })
        assertTrue(child.killed.await(1, TimeUnit.SECONDS))
    }

    @Test fun closeIsIdempotentAndClosesOwnershipPipeBeforeDestroyingWrapper() {
        val child = Child(ByteArrayInputStream(byteArrayOf()))
        val helper = ShellRootProcess(child)
        helper.close(); helper.close()
        assertTrue(child.killed.await(1, TimeUnit.SECONDS))
        assertEquals(1, child.closes.get())
        assertEquals(1, child.destroys.get())
        assertTrue(child.ownershipClosedBeforeDestroy.get())
        assertFalse(helper.alive())
    }
}
