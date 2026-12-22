package dev.agentreconcile;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.LinkedHashMap;
import java.util.Map;

@Component
final class Access {
    private final Map<String, byte[]> keys = new LinkedHashMap<>();

    Access(@Value("${AR_TOKENS:demo=agentreconcile-local-demo}") String entries) {
        for (String entry : entries.split(",")) {
            var parts = entry.split("=", 2);
            if (parts.length != 2 || !parts[0].matches("[a-z0-9][a-z0-9_-]{0,47}") || parts[1].length() < 16)
                throw new IllegalArgumentException("AR_TOKENS requires tenant=token entries and tokens of at least 16 characters");
            var value = parts[1].getBytes(StandardCharsets.UTF_8);
            if (keys.containsKey(parts[0]) || keys.values().stream().anyMatch(key -> MessageDigest.isEqual(key, value)))
                throw new IllegalArgumentException("Duplicate tenant or token");
            keys.put(parts[0], value);
        }
    }

    String tenant(String authorization) {
        if (authorization != null && authorization.startsWith("Bearer ")) {
            byte[] token = authorization.substring(7).getBytes(StandardCharsets.UTF_8);
            for (var entry : keys.entrySet()) if (MessageDigest.isEqual(entry.getValue(), token)) return entry.getKey();
        }
        throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "Invalid bearer token");
    }
}
