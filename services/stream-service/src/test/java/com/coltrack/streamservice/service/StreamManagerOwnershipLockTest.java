package com.coltrack.streamservice.service;

import org.junit.jupiter.api.Test;
import org.springframework.context.ConfigurableApplicationContext;

import javax.sql.DataSource;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.Mockito.*;

class StreamManagerOwnershipLockTest {
    @Test
    void secondManagerFailsClosedWhenDatabaseLockIsOwned() throws Exception {
        DataSource dataSource = mock(DataSource.class);
        Connection connection = mock(Connection.class);
        PreparedStatement statement = mock(PreparedStatement.class);
        ResultSet result = mock(ResultSet.class);
        when(dataSource.getConnection()).thenReturn(connection);
        when(connection.prepareStatement("SELECT pg_try_advisory_lock(?)")).thenReturn(statement);
        when(statement.executeQuery()).thenReturn(result);
        when(result.next()).thenReturn(true);
        when(result.getBoolean(1)).thenReturn(false);

        var lock = new StreamManagerOwnershipLock(dataSource, mock(ConfigurableApplicationContext.class));

        assertThrows(IllegalStateException.class, lock::acquire);
        verify(connection).close();
    }

    @Test
    void lostOwnershipConnectionRejectsFurtherManagerWork() throws Exception {
        DataSource dataSource = mock(DataSource.class);
        Connection connection = mock(Connection.class);
        PreparedStatement statement = mock(PreparedStatement.class);
        ResultSet result = mock(ResultSet.class);
        when(dataSource.getConnection()).thenReturn(connection);
        when(connection.prepareStatement("SELECT pg_try_advisory_lock(?)")).thenReturn(statement);
        when(statement.executeQuery()).thenReturn(result);
        when(result.next()).thenReturn(true);
        when(result.getBoolean(1)).thenReturn(true);
        when(connection.isValid(2)).thenReturn(false);

        var lock = new StreamManagerOwnershipLock(dataSource, mock(ConfigurableApplicationContext.class));
        lock.acquire();

        assertThrows(IllegalStateException.class, lock::assertOwned);
        assertThrows(IllegalStateException.class, lock::acquire);
        verify(connection).close();
    }

    @Test
    void validOwnerCanCheckAndReleaseItsSessionLock() throws Exception {
        DataSource dataSource = mock(DataSource.class);
        Connection connection = mock(Connection.class);
        PreparedStatement acquire = mock(PreparedStatement.class);
        PreparedStatement release = mock(PreparedStatement.class);
        ResultSet result = mock(ResultSet.class);
        when(dataSource.getConnection()).thenReturn(connection);
        when(connection.prepareStatement("SELECT pg_try_advisory_lock(?)")).thenReturn(acquire);
        when(connection.prepareStatement("SELECT pg_advisory_unlock(?)")).thenReturn(release);
        when(acquire.executeQuery()).thenReturn(result);
        when(result.next()).thenReturn(true);
        when(result.getBoolean(1)).thenReturn(true);
        when(connection.isValid(2)).thenReturn(true);

        var lock = new StreamManagerOwnershipLock(dataSource, mock(ConfigurableApplicationContext.class));
        lock.acquire();

        assertDoesNotThrow(lock::assertOwned);
        assertDoesNotThrow(lock::release);
        verify(release).executeQuery();
        verify(connection).close();
    }
}
