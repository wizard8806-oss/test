import com.teleofis.tcpclient.Dispatcher;
import com.teleofis.tcpclient.bridge.Server;
import com.teleofis.tcpclient.configuration.ConfigurationManager;
import com.teleofis.tcpclient.model.Device;
import com.teleofis.tcpclient.model.DeviceList;
import com.teleofis.tcpclient.model.Model;
import com.teleofis.tcpclient.model.ModelManager;
import io.netty.channel.ChannelInboundHandlerAdapter;
import io.netty.channel.embedded.EmbeddedChannel;
import java.io.BufferedReader;
import java.net.Socket;
import java.nio.channels.Channels;
import java.nio.channels.SeekableByteChannel;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.Collections;

/** One disposable, offline JVM per fixture. Synthetic labels only.
 *  Observe Gateway 2.9.1 log events during a read session or, with "quiet",
 *  after startup with no outgoing request and no access to earlier log entries.
 *  No M2M24 client, TCP listener, production profile or modem.
 */
public final class BindingReplay {
    static final Path LOG = Paths.get("logs", "gateway.log");

    static void checkLog(String label, int device, int registrations, int sent, int refused)
            throws Exception {
        checkLog(label, device, registrations, sent, refused, 0);
    }

    static void checkLog(String label, int device, int registrations, int sent, int refused,
                         long start) throws Exception {
        String port = "port " + GatewayLab.port;
        String mapping = "IMEI " + label + ", start listening on TCP " + port;
        String forward = "Sent to the remote device " + device + ": 8 bytes";
        for (int retry = 0; retry < 100; retry++) {
            int maps = 0, reads = 0, rejections = 0;
            if (Files.exists(LOG)) {
                try (SeekableByteChannel file = Files.newByteChannel(LOG);
                     BufferedReader lines = new BufferedReader(Channels.newReader(file.position(start), "UTF-8"))) {
                    String line;
                    while ((line = lines.readLine()) != null) {
                        if (line.contains("start listening on TCP")) {
                            GatewayLab.require(line.endsWith(mapping), "unexpected mapping");
                            maps++;
                        }
                        if (line.contains("Sent to the remote device")) {
                            GatewayLab.require(line.contains("[WorkThread Server on " + port + "]")
                                    && line.endsWith(forward), "unexpected forwarding record");
                            reads++;
                        }
                        if (line.endsWith("Client already connected, close new connection")) rejections++;
                    }
                }
            }
            if (maps == registrations && reads == sent && rejections == refused) return;
            Thread.sleep(10);
        }
        throw new IllegalStateException("missing or extra record");
    }

    static void read(Socket client, int tick) throws Exception {
        GatewayLab.send(client);
        GatewayLab.require(GatewayLab.forwarded(1500) > 0, "missing read");
        byte[] reply = GatewayLab.answer(tick);
        GatewayLab.gateway.writeData(reply);
        GatewayLab.read(client, reply);
    }

    static void quiet(String label, int id) throws Exception {
        // The old assignment belongs to fixture setup only. Do not truncate the log.
        long start = Files.size(LOG);
        for (int i = 0; i < 4; i++) {
            GatewayLab.gateway.writeData(new byte[]{(byte) (i + 1)});
        }
        GatewayLab.require(GatewayLab.forwarded(200) == 0, "unexpected uplink");
        checkLog(label, id, 0, 0, 0, start);
        try (Socket first = GatewayLab.client()) {
            checkLog(label, id, 1, 0, 0, start);
            GatewayLab.require(!GatewayLab.closed(first), "first client closed");
            try (Socket second = GatewayLab.client()) {
                checkLog(label, id, 2, 0, 1, start);
                GatewayLab.require(GatewayLab.closed(second), "second client not refused");
            }
            GatewayLab.require(!GatewayLab.closed(first), "first client lost");
            GatewayLab.require(GatewayLab.tx.isEmpty(), "unexpected forwarding");
        }
        System.out.println("QUIET passive=0 first=1 afterSecond=2 refused=1 forwarded=0");
    }

    static void run(String sample, boolean noRequests) throws Exception {
        GatewayLab.require(sample.matches("A1|B1|A2"), "unknown fixture");
        GatewayLab.require(!Files.exists(LOG.getParent())
                && !Files.exists(Paths.get("configuration.xml")), "use a clean lab directory");
        GatewayLab.MemoryPort.install();
        String label = "LAB-" + sample.charAt(0);
        int id = sample.charAt(1) - '0';
        ConfigurationManager.INSTANCE.get().serverListenType = 0;
        EmbeddedChannel uplink = new EmbeddedChannel(new GatewayLab.Sink(),
                new ChannelInboundHandlerAdapter());
        Dispatcher.INSTANCE.registerClientContext(uplink.pipeline().lastContext());
        Device d = new Device();
        d.setImei(label);
        d.setId(id);
        d.setName("lab");
        d.setEnabled(true);
        d.setExternalPort(GatewayLab.port);
        d.setChannel(uplink);
        Model model = new Model();
        model.setDeviceList(new DeviceList(Collections.singletonList(d)));
        model.setStarted(true);
        ModelManager.INSTANCE.setModel(model);
        GatewayLab.gateway = new Server(d);
        GatewayLab.require(GatewayLab.gateway.connect(), "memory listener");
        try {
            checkLog(label, id, 1, 0, 0);
            if (noRequests) {
                quiet(label, id);
                return;
            }
            try (Socket first = GatewayLab.client()) {
                read(first, 100);
                checkLog(label, id, 2, 1, 0);
                for (int i = 1; i < 18; i++) read(first, 100 + i);
                checkLog(label, id, 2, 18, 0);
                try (Socket other = GatewayLab.client()) {
                    checkLog(label, id, 3, 18, 1);
                    GatewayLab.require(GatewayLab.closed(other), "second client not refused");
                }
                read(first, 118);
                checkLog(label, id, 3, 19, 1);
                GatewayLab.require(GatewayLab.tx.isEmpty(), "unexpected read");
            }
        } finally {
            GatewayLab.gateway.disconnect();
        }
    }

    public static void main(String[] args) {
        try {
            GatewayLab.require(args.length == 1 || (args.length == 2 && args[1].equals("quiet")),
                    "one fixture, optionally quiet");
            run(args[0], args.length == 2);
            System.out.println("OK " + args[0]);
            System.exit(0);
        } catch (Throwable t) {
            t.printStackTrace();
            System.exit(1);
        }
    }
}
