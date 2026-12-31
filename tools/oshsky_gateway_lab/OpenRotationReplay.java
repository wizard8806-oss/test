import ch.qos.logback.classic.LoggerContext;
import ch.qos.logback.classic.encoder.PatternLayoutEncoder;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.rolling.DefaultTimeBasedFileNamingAndTriggeringPolicy;
import ch.qos.logback.core.rolling.RollingFileAppender;
import ch.qos.logback.core.rolling.TimeBasedRollingPolicy;
import java.net.NetworkInterface;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.attribute.BasicFileAttributes;
import java.time.Instant;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/** Synthetic, open-log rollover in an isolated JVM. No Gateway client or real input.
 * Run in an empty lab with only loopback and -Duser.timezone=UTC.
 */
public final class OpenRotationReplay {
    private static final List<String> START = List.of("LAB_BIND_A", "LAB_MAIN");
    private static final List<List<String>> TAILS = List.of(
            List.of("LAB_IDLE"),
            List.of("LAB_MAIN_END"),
            List.of("LAB_BIND_B"),
            List.of("LAB_MAIN_END", "LAB_MAIN"),
            List.of("LAB_BIND_B", "LAB_BIND_A"));

    private static void check(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    private static Object key(Path file) throws Exception {
        Object id = Files.readAttributes(file, BasicFileAttributes.class).fileKey();
        check(id != null);
        return id;
    }

    private static void run(Path root, Instant firstEvent, List<String> tail) throws Exception {
        Path dir = Files.createTempDirectory(root, "trial-");
        Path active = dir.resolve("sample.log");
        Path archive = dir.resolve("sample.2026-12-31.log");
        var ctx = new LoggerContext();
        ctx.start();
        try {
            var sink = new RollingFileAppender<ILoggingEvent>();
            sink.setContext(ctx);
            sink.setFile(active.toString());
            var encoder = new PatternLayoutEncoder();
            encoder.setContext(ctx);
            encoder.setPattern("%msg%n");
            encoder.start();
            sink.setEncoder(encoder);

            // Use the daily policy and retention of the packaged logger.
            // Only its private test clock advances. The OS clock stays untouched.
            var policy = new TimeBasedRollingPolicy<ILoggingEvent>();
            policy.setParent(sink);
            policy.setContext(ctx);
            policy.setFileNamePattern(dir.resolve("sample.%d{yyyy-MM-dd}.log").toString());
            policy.setMaxHistory(30);
            var clock = new DefaultTimeBasedFileNamingAndTriggeringPolicy<ILoggingEvent>();
            clock.setContext(ctx);
            clock.setCurrentTime(Instant.parse("2026-12-31T23:28:38Z").toEpochMilli());
            policy.setTimeBasedFileNamingAndTriggeringPolicy(clock);
            sink.setRollingPolicy(policy);
            policy.start();
            sink.start();
            check(sink.isStarted() && policy.isStarted());
            var logger = ctx.getLogger("trial");
            logger.addAppender(sink);
            START.forEach(logger::info);

            Object old = key(active);
            try (var reader = Files.newBufferedReader(active)) {
                check(START.equals(reader.lines().toList()));
                // Even two lines in the same millisecond must survive a switch back.
                clock.setCurrentTime(Instant.parse("2026-12-31T23:59:59.999Z").toEpochMilli());
                tail.forEach(logger::info);
                clock.setCurrentTime(firstEvent.toEpochMilli());
                check(key(active).equals(old) && !Files.exists(archive));
                logger.info("LAB_NEXT");
                Object fresh = key(active);
                check(!fresh.equals(old) && old.equals(key(archive)));
                // A reader reopening only the active path sees identical data
                // for the quiet and the disconnected histories.
                check(Files.readAllLines(active).equals(List.of("LAB_NEXT")));
                check(reader.lines().toList().equals(tail));
                var expected = new ArrayList<>(START);
                expected.addAll(tail);
                check(Files.readAllLines(archive).equals(expected));
                logger.info("LAB_AFTER");
                check(fresh.equals(key(active)));
                check(Files.readAllLines(active).equals(List.of("LAB_NEXT", "LAB_AFTER")));
            }
        } finally {
            ctx.stop();
        }
    }

    public static void main(String[] args) throws Exception {
        check(args.length == 0 && ZoneId.systemDefault().getId().equals("UTC"));
        for (var nic : Collections.list(NetworkInterface.getNetworkInterfaces())) check(nic.isLoopback());
        Path root = Files.createDirectory(Path.of("synthetic-rollover"));
        for (String at : List.of("2027-01-01T00:00:00Z", "2027-01-01T01:49:43Z", "2027-01-02T00:00:00Z")) {
            for (var tail : TAILS) {
                run(root, Instant.parse(at), tail);
                System.out.println("PASS " + at + " " + tail);
            }
        }
    }
}
