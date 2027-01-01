import com.teleofis.tcpclient.bridge.Server;
import com.teleofis.tcpclient.bridge.client.ClientNettyHandler;
import com.teleofis.tcpclient.configuration.ConfigurationManager;
import com.teleofis.tcpclient.model.*;
import io.netty.channel.embedded.EmbeddedChannel;
import java.net.NetworkInterface;
import java.net.Socket;
import java.nio.file.*;
import java.util.*;

/** Replay the order seen in archived sessions with two Gateway components.
 * The fixture supplies lifecycle events, not the UI or service that schedules them.
 * Run once per empty, private, loopback-only lab. No station or OS socket.
 */
public final class RestartReplay {
    private static final String LABEL = "LAB-A";
    private static final Path LOG = Paths.get("logs", "gateway.log");
    private final Device device = new Device();
    private final Model model = new Model();
    private EmbeddedChannel mainChannel;
    private Server listener;
    private Thread worker;

    // A log entry can precede the in-memory accept loop. Wait for the loop
    // itself so a stop cannot race its first read from the synthetic queue.
    private static Thread awaitListener() throws Exception {
        for (int n = 0; n < 100; n++) {
            for (Map.Entry<Thread, StackTraceElement[]> t : Thread.getAllStackTraces().entrySet()) {
                if (t.getKey().getState() != Thread.State.TIMED_WAITING) continue;
                for (StackTraceElement frame : t.getValue()) {
                    if (frame.getClassName().equals(GatewayLab.MemoryPort.class.getName())
                            && frame.getMethodName().equals("accept")) return t.getKey();
                }
            }
            Thread.sleep(10);
        }
        throw new IllegalStateException("lab listener never waited for a client");
    }

    private RestartReplay() {
        ConfigurationManager.INSTANCE.get().serverListenType = 0;
        device.setImei(LABEL);
        device.setId(1);
        device.setName("lab");
        device.setEnabled(true);
        device.setExternalPort(GatewayLab.port);
        model.setDeviceList(new DeviceList(Collections.singletonList(device)));
        ModelManager.INSTANCE.setModel(model);
    }

    // Supply the archived startup order. Gateway itself emits both log entries.
    private void up(boolean replayDelay) throws Exception {
        model.setStarted(true);
        mainChannel = new EmbeddedChannel(new GatewayLab.Sink(), new ClientNettyHandler());
        mainChannel.checkException();
        GatewayLab.require(mainChannel.isActive(), "local channel missing");
        device.setChannel(mainChannel);
        // Give both causes the same artificial delay near the archived range.
        // This is a controlled input, not a measurement of startup performance.
        if (replayDelay) Thread.sleep(140);
        if (listener == null) {
            listener = new Server(device);
            GatewayLab.require(listener.connect(), "memory listener missing");
            worker = awaitListener();
        } else {
            GatewayLab.require(worker == awaitListener(), "listener unexpectedly changed");
        }
    }

    private void down(boolean keepListener) throws Exception {
        if (!keepListener) {
            model.setStarted(false);
            listener.disconnect();
            listener = null;
            worker.join(1500);
            GatewayLab.require(!worker.isAlive(), "old listener still running");
            GatewayLab.require(GatewayLab.MemoryPort.pending.isEmpty(), "old listener not released");
        }
        mainChannel.close().syncUninterruptibly();
        mainChannel.checkException();
        GatewayLab.require(!mainChannel.isActive(), "old channel still active");
    }

    // M = main channel active, A = assignment announced. This is not an admission test.
    private static String events() throws Exception {
        StringBuilder order = new StringBuilder();
        for (String line : Files.readAllLines(LOG)) {
            if (line.endsWith("Connected to: embedded")) order.append('M');
            if (line.contains("start listening on TCP")) {
                GatewayLab.require(line.endsWith("IMEI " + LABEL + ", start listening on TCP port "
                        + GatewayLab.port), "unexpected mapping");
                order.append('A');
            }
            GatewayLab.require(!line.contains("Sent to the remote device"), "unexpected forward");
            GatewayLab.require(!line.contains("Client already connected"), "unexpected refusal");
        }
        return order.toString();
    }

    private static void expect(String expected) throws Exception {
        for (int n = 0; n < 100; n++) {
            if (Files.isRegularFile(LOG) && events().equals(expected)) return;
            Thread.sleep(10);
        }
        throw new AssertionError("unexpected event order " + events());
    }

    private void run(String kind) throws Exception {
        up(false);
        expect("MA");
        String expected = "MA";
        if (!kind.equals("once")) {
            boolean client = kind.equals("client");
            boolean keep = kind.equals("retained") || client;
            Thread original = worker;
            down(keep);
            up(!keep || client);
            GatewayLab.require((worker == original) == keep, "wrong listener generation");
            expected += keep ? "M" : "MA";
            expect(expected);
            if (client) {
                // Same listener after MAIN recovery. Queue an empty client in MemoryPort.
                // The generation is known to the fixture, never inferred from the log.
                try (Socket first = GatewayLab.client()) {
                    expected += "A";
                    expect(expected);
                    GatewayLab.require(!GatewayLab.closed(first), "empty client refused");
                    GatewayLab.require(original == awaitListener(), "listener replaced");
                }
            }
        }
        down(false);
        GatewayLab.require(events().equals(expected), "changed on close");
        // The sink discards all channel setup traffic. A positive entry would mean
        // it observed the lab FC03 request, which this fixture must never send.
        GatewayLab.require(GatewayLab.tx.stream().allMatch(v -> v == -1L), "unexpected test query");
        System.out.println("CHECKED " + kind + " " + expected);
    }

    public static void main(String[] args) {
        try {
            GatewayLab.require(args.length == 1 && args[0].matches("once|recreated|retained|client"), "fixture");
            for (NetworkInterface n : Collections.list(NetworkInterface.getNetworkInterfaces()))
                GatewayLab.require(n.isLoopback(), "isolated lab required");
            GatewayLab.require(!Files.exists(LOG.getParent()) && !Files.exists(Paths.get("configuration.xml")),
                    "empty lab required");
            GatewayLab.MemoryPort.install();
            new RestartReplay().run(args[0]);
            System.exit(0);
        } catch (Throwable e) {
            e.printStackTrace();
            System.exit(1);
        }
    }
}
