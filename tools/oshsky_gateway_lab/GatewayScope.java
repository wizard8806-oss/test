import com.teleofis.tcpclient.Dispatcher;
import com.teleofis.tcpclient.bridge.Server;
import com.teleofis.tcpclient.configuration.ConfigurationManager;
import com.teleofis.tcpclient.model.Device;
import com.teleofis.tcpclient.model.DeviceList;
import com.teleofis.tcpclient.model.Model;
import com.teleofis.tcpclient.model.ModelManager;
import io.netty.channel.ChannelInboundHandlerAdapter;
import io.netty.channel.embedded.EmbeddedChannel;
import java.io.IOException;
import java.net.Socket;
import java.net.SocketException;
import java.util.Arrays;
import java.util.Locale;

/** Two synthetic routes in the same instance. No production configuration,
 *  network uplink, client application, PLC or MasterOPC. Loopback lab only. */
public final class GatewayScope {
    static final class Route implements AutoCloseable {
        final Device device = new Device();
        final LateReplies.Block block;
        final int number, port;
        Server server;
        Socket current;
        int reads, changes;

        Route(int id, EmbeddedChannel uplink, LateReplies.Block query) throws Exception {
            GatewayLab.stock();
            port = GatewayLab.port;
            number = id;
            block = query;
            device.setName("simulation-" + id);
            device.setId(id);
            device.setEnabled(true);
            device.setExternalPort(port);
            device.setChannel(uplink);
        }
        void open() throws Exception {
            server = new Server(device);
            GatewayLab.require(server.connect(), "bind failed");
        }
        Socket connect() throws IOException {
            Socket s = new Socket(GatewayLab.LOOP, port);
            s.setTcpNoDelay(true);
            s.setSoTimeout(1800);
            return s;
        }
        long send(Socket s) throws Exception {
            GatewayLab.require(LateReplies.forwarded.isEmpty(), "unexpected forwarding");
            LateReplies.send(s, block);
            LateReplies.Request r = LateReplies.request(2);
            GatewayLab.require(r.block == block, "wrong request");
            return r.at;
        }
        void reply(Socket s, byte[] data) throws Exception {
            server.writeData(data);
            GatewayLab.read(s, data);
        }
        void check() throws Exception {
            send(current);
            reply(current, block.reply(number * 10000 + ++reads));
        }
        void contest(int mode, int tick, Route other) throws Exception {
            send(current);
            reply(current, new byte[]{0});
            long zero = System.nanoTime();
            other.check();
            GatewayLab.waitUntil(zero + tick * 1000000L);
            long attempt = System.nanoTime();
            Socket next = connect();
            try {
                if (mode == 0) {
                    try { LateReplies.send(next, block); } catch (SocketException ignored) {}
                    GatewayLab.require(GatewayLab.closed(next), "new client not rejected");
                    GatewayLab.require(LateReplies.forwarded.isEmpty(), "rejected query forwarded");
                    reply(current, block.reply(number * 10000 + 1001));
                } else {
                    long sent = send(next);
                    GatewayLab.waitUntil(sent + 150000000L);
                    reply(next, block.reply(number * 10000 + 1001));
                    GatewayLab.waitUntil(sent + 270000000L);
                    reply(next, block.reply(number * 10000 + 1011));
                    GatewayLab.require(GatewayLab.closed(current), "old client still open");
                    current.close();
                    current = next;
                    next = null;
                    changes++;
                }
            } finally {
                if (next != null) next.close();
            }
            check();
            other.check();
            System.out.printf(Locale.ROOT,
                    "SCOPE mode=%d route=%d wait_ms=%.3f kept=%s delayed=%s control=ok%n",
                    mode, number, (attempt - zero) / 1e6, mode==0 ? "old":"new", mode==0 ? "old":"new");
        }
        public void close() throws Exception {
            if (current != null) current.close();
            if (server != null) server.disconnect();
        }
    }
    static void run(int tick, int first) throws Exception {
        GatewayLab.start = System.nanoTime();
        EmbeddedChannel uplink = new EmbeddedChannel(new LateReplies.Observe(), new ChannelInboundHandlerAdapter());
        Dispatcher.INSTANCE.registerClientContext(uplink.pipeline().lastContext());
        ConfigurationManager.INSTANCE.get().serverListenType = first;
        try (Route a = new Route(1, uplink, LateReplies.ONE);
             Route b = new Route(2, uplink, LateReplies.FOUR)) {
            GatewayLab.require(a.port != b.port, "duplicate test port");
            Model model = new Model();
            model.setDeviceList(new DeviceList(Arrays.asList(a.device, b.device)));
            model.setStarted(true);
            ModelManager.INSTANCE.setModel(model);
            a.open();
            b.open();
            Thread.sleep(250);
            a.current = a.connect();
            b.current = b.connect();
            for (int mode : new int[]{first, 1-first, first}) {
                ConfigurationManager.INSTANCE.get().serverListenType = mode;
                a.check();
                b.check();
                a.contest(mode, tick, b);
                b.contest(mode, tick, a);
            }
            GatewayLab.require(a.changes == 1+first && a.changes == b.changes, "switch count");
            GatewayLab.require(LateReplies.forwarded.isEmpty(), "leftover data");
            System.out.printf(Locale.ROOT, "VERIFIED first=%d tick=%d checks=%d changes=%d%n",
                    first, tick, a.reads+b.reads, a.changes+b.changes);
        }
    }
    public static void main(String[] args) {
        try {
            GatewayLab.require(args.length == 2 && args[0].matches("0|1")
                    && args[1].matches("10s|3s|quick"), "first mode and interval required");
            run(args[1].equals("10s") ? 10000 : args[1].equals("3s") ? 3000 : 400,
                    Integer.parseInt(args[0]));
            System.exit(0);
        } catch (Throwable error) {
            error.printStackTrace();
            System.exit(1);
        }
    }
}
