import com.teleofis.tcpclient.Dispatcher;
import com.teleofis.tcpclient.bridge.Server;
import com.teleofis.tcpclient.configuration.ConfigurationManager;
import com.teleofis.tcpclient.model.*;
import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;
import org.slf4j.LoggerFactory;
import io.netty.buffer.ByteBuf;
import io.netty.channel.*;
import io.netty.channel.embedded.EmbeddedChannel;
import io.netty.util.ReferenceCountUtil;
import java.net.Socket;
import java.nio.file.*;
import java.security.MessageDigest;
import java.util.*;
import java.util.concurrent.*;

/** Two synthetic listeners in a private loopback-only namespace, one memory uplink.
 * No gateway profile, M2M24 client, physical device or external peer. One JVM per case.
 */
public final class RouteReplay {
    private static final Path LOG = Paths.get("logs", "gateway.log");

    // Compare whole writes without decoding the service protocol. Never save raw traffic.
    private static final class Tap extends ChannelOutboundHandlerAdapter {
        final BlockingQueue<byte[]> writes = new LinkedBlockingQueue<>();
        volatile boolean reject;
        volatile int failures;

        @Override public void write(ChannelHandlerContext ctx, Object msg, ChannelPromise done) {
            try {
                ByteBuf b = (ByteBuf) msg;
                byte[] copy = new byte[b.readableBytes()];
                b.getBytes(b.readerIndex(), copy);
                if (reject) {
                    Throwable failure = new java.io.IOException("simulated failed uplink");
                    done.setFailure(failure);
                    GatewayLab.require(done.isDone() && !done.isSuccess() && done.cause() == failure,
                            "outbound failure not recorded");
                    failures++;
                } else {
                    done.setSuccess();
                    GatewayLab.require(done.isSuccess(), "outbound success not recorded");
                }
                writes.add(copy);
            } finally {
                ReferenceCountUtil.release(msg);
            }
        }
    }

    private static final class Branch implements AutoCloseable {
        final Device device = new Device();
        final int port;
        final String label;
        final int key;
        Server server;
        Socket client;
        byte[] firstWrite;
        int requests;

        Branch(EmbeddedChannel main, int index, boolean labels, boolean keys) throws Exception {
            GatewayLab.stock(); // refuses any interface other than loopback
            port = GatewayLab.port;
            label = (index == 0) != labels ? "LAB-A" : "LAB-B";
            key = (index == 0) != keys ? 1 : 2;
            device.setImei(label);
            device.setId(key);
            device.setName("line" + index);
            device.setExternalPort(port);
            device.setEnabled(true);
            device.setChannel(main);
        }

        void start() throws Exception {
            server = new Server(device);
            GatewayLab.require(server.connect(), "test listener missing");
        }

        void open() throws Exception {
            client = new Socket(GatewayLab.LOOP, port);
            client.setSoTimeout(1500);
        }

        void read(Tap tap, boolean reply) throws Exception {
            GatewayLab.require(tap.writes.isEmpty(), "unexpected extra write");
            GatewayLab.send(client);
            byte[] write = tap.writes.poll(1500, TimeUnit.MILLISECONDS);
            GatewayLab.require(write != null, "no outbound write");
            boolean found = false;
            for (int i = 0; i <= write.length - GatewayLab.query.length; i++) {
                if (Arrays.equals(write, i, i + GatewayLab.query.length,
                        GatewayLab.query, 0, GatewayLab.query.length)) found = true;
            }
            GatewayLab.require(found, "test request missing from write");
            if (firstWrite == null) firstWrite = write;
            GatewayLab.require(Arrays.equals(write, firstWrite), "write changed on repeat");
            requests++;
            // An identical synthetic reply is injected by the fixture, not by the uplink.
            if (reply) {
                byte[] fixed = GatewayLab.answer(100);
                server.writeData(fixed);
                GatewayLab.read(client, fixed);
            } else {
                GatewayLab.require(!GatewayLab.closed(client), "client disconnected");
            }
        }

        boolean logged(int declarations) throws Exception {
            int maps = 0, sends = 0;
            if (!Files.isRegularFile(LOG)) return false;
            for (String line : Files.readAllLines(LOG)) {
                if (line.contains("start listening on TCP") && line.endsWith("port " + port)) {
                    GatewayLab.require(line.endsWith("IMEI " + label +
                        ", start listening on TCP port " + port), "wrong declaration");
                    maps++;
                }
                if (line.contains("Sent to the remote device") &&
                        line.contains("[WorkThread Server on port " + port + "]")) {
                    GatewayLab.require(line.endsWith("Sent to the remote device " + key +
                        ": 8 bytes"), "wrong sending event");
                    sends++;
                }
                GatewayLab.require(!line.contains("Client already connected"), "client refused");
            }
            return maps == declarations && sends == requests;
        }

        String digest() throws Exception {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(firstWrite));
        }

        public void close() throws java.io.IOException {
            try {
                if (client != null) client.close();
            } finally {
                if (server != null) server.disconnect();
            }
        }
    }

    private static void check(Branch a, Branch b, int announcements) throws Exception {
        for (int i = 0; i < 100; i++) {
            if (a.logged(announcements) && b.logged(announcements)) return;
            Thread.sleep(10);
        }
        throw new AssertionError("incomplete or duplicate log events");
    }

    private static void run(String mode) throws Exception {
        boolean labels = mode.equals("labels") || mode.equals("both");
        boolean keys = mode.equals("keys") || mode.equals("both");
        Tap tap = new Tap();
        EmbeddedChannel main = new EmbeddedChannel(tap, new ChannelInboundHandlerAdapter());
        Dispatcher.INSTANCE.registerClientContext(main.pipeline().lastContext());
        ConfigurationManager.INSTANCE.get().serverListenType = 0;
        try (Branch a = new Branch(main, 0, labels, keys);
             Branch b = new Branch(main, 1, labels, keys)) {
            GatewayLab.require(a.port != b.port, "same test port");
            Model model = new Model();
            model.setDeviceList(new DeviceList(Arrays.asList(a.device, b.device)));
            model.setStarted(true);
            ModelManager.INSTANCE.setModel(model);
            a.start();
            b.start();
            check(a, b, 1);
            a.open();
            b.open();
            check(a, b, 2);
            for (Branch branch : List.of(a, b, b, a)) {
                branch.read(tap, true);
                check(a, b, 2);
            }
            // A local success without a reply, then a failed write to the fake uplink.
            a.read(tap, false);
            check(a, b, 2);
            tap.reject = true;
            b.read(tap, false);
            GatewayLab.require(tap.failures == 1, "missing synthetic write failure");
            check(a, b, 2);
            main.checkException();
            GatewayLab.require(tap.writes.isEmpty(), "extra writes");
            GatewayLab.require(!Arrays.equals(a.firstWrite, b.firstWrite), "indistinguishable outputs");
            System.out.println("CHECKED " + mode + " " + a.digest() + " " + b.digest());
        } finally {
            main.close().syncUninterruptibly();
        }
    }

    public static void main(String[] args) {
        try {
            GatewayLab.require((args.length == 1 || (args.length == 2 && args[1].equals("verbose")))
                    && args[0].matches("base|labels|keys|both"), "fixture");
            GatewayLab.require(!Files.exists(LOG.getParent()) && !Files.exists(Paths.get("configuration.xml")),
                    "fresh isolated directory required");
            // Optional comparison applies only to this disposable laboratory JVM.
            if (args.length == 2) {
                Logger lab = (Logger) LoggerFactory.getLogger("com.teleofis");
                lab.setLevel(Level.TRACE);
                GatewayLab.require(LoggerFactory.getLogger(Dispatcher.class).isTraceEnabled()
                        && LoggerFactory.getLogger(Server.class).isTraceEnabled(), "logging level");
            }
            run(args[0]);
            System.exit(0);
        } catch (Throwable e) {
            e.printStackTrace();
            System.exit(1);
        }
    }
}
