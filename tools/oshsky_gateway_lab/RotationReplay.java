import java.nio.file.*;
import java.nio.file.attribute.*;
import java.time.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/** Run inside a new isolated lab with an empty working directory per trial.
 * Uses only the packaged logger. Never open existing logs or set a system clock.
 */
public final class RotationReplay {
    static Object identity(Path path) throws Exception {
        return Files.readAttributes(path, BasicFileAttributes.class).fileKey();
    }
    static void check(boolean ok) { if (!ok) throw new AssertionError(); }
    public static void main(String[] args) throws Exception {
        check(args.length == 1 && args[0].matches("previous|current"));
        for (java.net.NetworkInterface nic : Collections.list(java.net.NetworkInterface.getNetworkInterfaces())) {
            check(nic.isLoopback());
        }
        boolean yesterday = args[0].equals("previous");
        Path logs = Files.createDirectory(Paths.get("logs"));
        Path file = logs.resolve("gateway.log");
        LocalDate date = LocalDate.now().minusDays(yesterday ? 1 : 0);
        Path archive = logs.resolve("gateway." + date + ".log");
        Files.write(file, Arrays.asList("SYNTHETIC_BEFORE"), StandardCharsets.UTF_8, StandardOpenOption.CREATE_NEW);
        Files.setLastModifiedTime(file, FileTime.from(date.atStartOfDay(ZoneId.systemDefault()).toInstant()));
        Object before = identity(file);
        Logger out = LoggerFactory.getLogger("test");
        check(before.equals(identity(file)) && !Files.exists(archive));
        out.info("SYNTHETIC_FIRST");
        Object first = identity(file);
        check(first.equals(before) != yesterday);
        check(Files.exists(archive) == yesterday);
        if (yesterday) check(before.equals(identity(archive)) && Files.readAllLines(archive).equals(Arrays.asList("SYNTHETIC_BEFORE")));
        out.info("SYNTHETIC_SECOND");
        check(first.equals(identity(file)));
        List<String> rows = Files.readAllLines(file);
        check(rows.size() == (yesterday ? 2 : 3));
        check(rows.get(rows.size()-2).endsWith("SYNTHETIC_FIRST"));
        check(rows.get(rows.size()-1).endsWith("SYNTHETIC_SECOND"));
        if (!yesterday) check(rows.get(0).equals("SYNTHETIC_BEFORE"));
        System.out.println("CHECKED " + args[0] + " movedOnFirst=" + yesterday + " stableSecond=true");
    }
}
