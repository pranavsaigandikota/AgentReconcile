package dev.agentreconcile;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

import java.io.IOException;
import java.sql.*;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.function.UnaryOperator;

import static dev.agentreconcile.LocalRuns.RunRecord;

@Component
final class PostgresRuns {
    private final ObjectMapper json;
    private final String url;
    private final String username;
    private final String password;

    PostgresRuns(ObjectMapper json, @Value("${AR_DB_URL:}") String url,
                 @Value("${AR_DB_USER:agentreconcile}") String username,
                 @Value("${AR_DB_PASSWORD:}") String password) throws SQLException {
        this.json = json;
        this.url = url;
        this.username = username;
        this.password = password;
        if (enabled()) {
            try (var connection = connect(); var schema = connection.createStatement()) {
                schema.executeUpdate("""
                    CREATE TABLE IF NOT EXISTS ar_runs (
                        tenant text NOT NULL, id uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
                        payload jsonb NOT NULL, PRIMARY KEY (tenant, id)
                    )
                    """);
                schema.executeUpdate("CREATE INDEX IF NOT EXISTS ar_runs_recent ON ar_runs (tenant, created_at DESC)");
            }
        }
    }

    boolean enabled() {
        return !url.isBlank();
    }

    private Connection connect() throws SQLException {
        return DriverManager.getConnection(url, username, password);
    }

    void insert(String tenant, RunRecord run) throws IOException {
        try (var connection = connect(); var statement = connection.prepareStatement(
                "INSERT INTO ar_runs (tenant, id, payload) VALUES (?, ?, CAST(? AS jsonb))")) {
            statement.setString(1, tenant);
            statement.setObject(2, run.id());
            statement.setString(3, json.writeValueAsString(run));
            statement.executeUpdate();
        } catch (SQLException error) {
            throw new IOException("Run insert failed", error);
        }
    }

    RunRecord read(String tenant, UUID id) throws IOException {
        try (var connection = connect()) {
            return read(connection, tenant, id, false);
        } catch (SQLException error) {
            throw new IOException("Run lookup failed", error);
        }
    }

    private RunRecord read(Connection connection, String tenant, UUID id, boolean lock) throws SQLException, IOException {
        String query = "SELECT payload FROM ar_runs WHERE tenant = ? AND id = ?";
        if (lock) query += " FOR UPDATE";
        try (var statement = connection.prepareStatement(query)) {
            statement.setString(1, tenant);
            statement.setObject(2, id);
            try (var rows = statement.executeQuery()) {
                if (!rows.next()) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Run not found");
                return json.readValue(rows.getString(1), RunRecord.class);
            }
        }
    }

    List<RunRecord> list(String tenant) throws IOException {
        try (var connection = connect(); var statement = connection.prepareStatement(
                "SELECT payload FROM ar_runs WHERE tenant = ? ORDER BY created_at DESC LIMIT 40")) {
            statement.setString(1, tenant);
            try (var rows = statement.executeQuery()) {
                var result = new ArrayList<RunRecord>();
                while (rows.next()) result.add(json.readValue(rows.getString(1), RunRecord.class));
                return result;
            }
        } catch (SQLException error) {
            throw new IOException("Run listing failed", error);
        }
    }

    RunRecord update(String tenant, UUID id, UnaryOperator<RunRecord> action) throws IOException {
        try (var connection = connect()) {
            connection.setAutoCommit(false);
            try {
                var original = read(connection, tenant, id, true);
                var updated = action.apply(original);
                if (updated != original) {
                    try (var statement = connection.prepareStatement(
                            "UPDATE ar_runs SET payload = CAST(? AS jsonb) WHERE tenant = ? AND id = ?")) {
                        statement.setString(1, json.writeValueAsString(updated));
                        statement.setString(2, tenant);
                        statement.setObject(3, id);
                        statement.executeUpdate();
                    }
                }
                connection.commit();
                return updated;
            } catch (SQLException | IOException | RuntimeException error) {
                try {
                    connection.rollback();
                } catch (SQLException rollbackError) {
                    error.addSuppressed(rollbackError);
                }
                throw error;
            }
        } catch (SQLException error) {
            throw new IOException("Run update failed", error);
        }
    }
}
