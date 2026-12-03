package com.coltrack.streamservice.service;

import jakarta.annotation.PreDestroy;
import lombok.extern.slf4j.Slf4j;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import javax.sql.DataSource;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;

/** Holds one PostgreSQL session lock for the lifetime of the active StreamManager. */
@Slf4j
@Component
public class StreamManagerOwnershipLock {
    private static final long LOCK_KEY = 0x53545245414D4752L; // "STREAMGR"

    private final DataSource dataSource;
    private final ConfigurableApplicationContext applicationContext;
    private Connection ownerConnection;
    private boolean ownershipLost;

    public StreamManagerOwnershipLock(DataSource dataSource, ConfigurableApplicationContext applicationContext) {
        this.dataSource = dataSource;
        this.applicationContext = applicationContext;
    }

    public synchronized void acquire() {
        if (ownershipLost) {
            throw new IllegalStateException("StreamManager ownership cannot be reacquired after connection loss");
        }
        if (ownerConnection != null && !ownershipLost) {
            assertOwned();
            return;
        }

        Connection candidate = null;
        try {
            candidate = dataSource.getConnection();
            try (PreparedStatement statement = candidate.prepareStatement("SELECT pg_try_advisory_lock(?)")) {
                statement.setLong(1, LOCK_KEY);
                try (ResultSet result = statement.executeQuery()) {
                    if (!result.next() || !result.getBoolean(1)) {
                        throw new IllegalStateException("Another StreamManager already owns media pipeline control");
                    }
                }
            }
            ownerConnection = candidate;
            ownershipLost = false;
        } catch (SQLException failure) {
            closeQuietly(candidate);
            throw new IllegalStateException("Could not acquire StreamManager ownership", failure);
        } catch (RuntimeException failure) {
            closeQuietly(candidate);
            throw failure;
        }
    }

    public synchronized void assertOwned() {
        if (ownerConnection == null || ownershipLost) {
            throw new OwnershipLostException("This StreamManager does not own media pipeline control");
        }
        try {
            if (!ownerConnection.isValid(2)) {
                throw new SQLException("ownership connection is no longer valid");
            }
        } catch (SQLException failure) {
            ownershipLost = true;
            closeQuietly(ownerConnection);
            ownerConnection = null;
            throw new OwnershipLostException("StreamManager ownership connection was lost", failure);
        }
    }

    @Scheduled(fixedDelayString = "${STREAM_MANAGER_OWNERSHIP_CHECK_INTERVAL_MS:5000}")
    public void verifyOwnership() {
        synchronized (this) {
            if (ownerConnection == null || ownershipLost) return;
        }
        try {
            assertOwned();
        } catch (IllegalStateException lost) {
            log.error("StreamManager lost database ownership; shutting down this application instance");
            applicationContext.close();
        }
    }

    @PreDestroy
    public synchronized void release() {
        Connection connection = ownerConnection;
        ownerConnection = null;
        if (connection == null) return;
        try (PreparedStatement statement = connection.prepareStatement("SELECT pg_advisory_unlock(?)")) {
            statement.setLong(1, LOCK_KEY);
            try (ResultSet ignored = statement.executeQuery()) {
                // Closing the session also releases the lock if the server is unavailable.
            }
        } catch (SQLException ignored) {
            // The connection close below releases any surviving session lock.
        } finally {
            closeQuietly(connection);
        }
    }

    public static final class OwnershipLostException extends IllegalStateException {
        public OwnershipLostException(String message) { super(message); }
        public OwnershipLostException(String message, Throwable cause) { super(message, cause); }
    }

    private static void closeQuietly(Connection connection) {
        if (connection == null) return;
        try {
            connection.close();
        } catch (SQLException ignored) {
            // No additional action can safely recover a failed connection.
        }
    }
}
