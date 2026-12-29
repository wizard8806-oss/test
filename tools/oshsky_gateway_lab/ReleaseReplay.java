import java.net.InetSocketAddress;
import java.net.Socket;
import java.net.SocketException;
import java.nio.channels.SocketChannel;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.Locale;

/** Connection lifecycle experiment. Isolated Linux loopback only. No real
 *  uplink, OPC software, device traffic or configuration files.
 *
 *  All variants use a single synthetic reader and the same Gateway component.
 *  No assumptions about how a real MasterOPC reader ends its TCP session.
 */
public final class ReleaseReplay {
    static final LateReplies.Block AFTER = new LateReplies.Block(132, 4);
    static final byte[] EXTRA = {(byte)0x59};

    // Aggregate kernel counter in this otherwise empty network namespace.
    // Sample only around the first close, before making any retry.
    static long resets() throws Exception {
        int index = -1;
        for (String line : Files.readAllLines(Paths.get("/proc/net/snmp"))) {
            if (!line.startsWith("Tcp:")) continue;
            String[] fields = line.split("\\s+");
            if (index >= 0) return Long.parseLong(fields[index]);
            index = java.util.Arrays.asList(fields).indexOf("OutRsts");
        }
        throw new IllegalStateException("no TCP reset counter");
    }

    // Check just the established endpoints of our own temporary test pair.
    static int established(int client) throws Exception {
        String a = String.format(Locale.ROOT, "0100007F:%04X", client);
        String b = String.format(Locale.ROOT, "0100007F:%04X", GatewayLab.port);
        int count = 0;
        for (String line : Files.readAllLines(Paths.get("/proc/net/tcp"))) {
            String[] fields = line.trim().split("\\s+");
            if (fields.length > 3 && fields[3].equals("01") &&
                    ((fields[1].equals(a) && fields[2].equals(b)) ||
                     (fields[1].equals(b) && fields[2].equals(a)))) count++;
        }
        return count;
    }

    static int prepare(Socket client, String kind, byte[] body) throws Exception {
        boolean plain = kind.equals("plain") || kind.equals("normal");
        boolean single = kind.equals("single") || kind.equals("live") || kind.equals("split");
        int prefix = kind.equals("nonzero") ? 89 : 0;
        byte[] data = plain ? body : new byte[single ? 1 : body.length + 1];
        if (!plain) {
            data[0] = (byte)prefix;
            if (!single) System.arraycopy(body, 0, data, 1, body.length);
        }
        GatewayLab.gateway.writeData(data);
        if (!plain) GatewayLab.read(client, new byte[]{(byte)prefix});
        if (!single) {
            long until = System.nanoTime() + 500000000L;
            while (client.getInputStream().available() < body.length && System.nanoTime() < until)
                Thread.sleep(1);
            if (kind.equals("drain") || kind.equals("normal"))
                GatewayLab.read(client, body);
        }
        int unread = client.getInputStream().available();
        GatewayLab.require(unread == (single || kind.equals("normal") || kind.equals("drain")
                ? 0 : body.length), "unexpected queued bytes");
        if (kind.equals("finish")) {
            client.shutdownOutput();
            GatewayLab.read(client, body);  // discard test remainder
            GatewayLab.require(client.getInputStream().read() == -1, "no end of stream");
        }
        if (!kind.equals("live")) client.close();
        return unread;
    }

    // Test success by a request reaching the synthetic uplink and fresh data
    // returning. A successful local connect alone is not counted.
    static boolean retry(EveningReplay.Observer peer, int marker) throws Exception {
        try (Socket next = GatewayLab.client()) {
            peer.expected = AFTER.query;
            try {
                LateReplies.send(next, AFTER);
            } catch (SocketException closedEarly) {
                // A refused client can already be closed before its write.
            }
            if (GatewayLab.forwarded(250) <= 0) {
                GatewayLab.require(GatewayLab.closed(next), "no definite refusal");
                return false;
            }
            byte[] fresh = AFTER.reply(marker);
            GatewayLab.gateway.writeData(fresh);
            GatewayLab.read(next, fresh);
            return true;
        }
    }

    static void run(String reader, String kind, int size, int mode, int wait) throws Exception {
        GatewayLab.require(reader.matches("stream|channel"), "reader");
        GatewayLab.require(kind.matches("normal|single|live|unread|plain|nonzero|drain|finish|split"), "case");
        GatewayLab.require(size == 7 || size == 13 || size == 37 || size == 57, "reply size");
        GatewayLab.require(mode == 0 || mode == 1, "policy");
        GatewayLab.require(wait == 3000 || wait == 10000, "interval");
        GatewayLab.stock();
        EveningReplay.Observer peer = new EveningReplay.Observer();
        GatewayLab.init(mode, peer);
        try (Socket first = reader.equals("stream") ? GatewayLab.client() :
                SocketChannel.open(new InetSocketAddress(GatewayLab.LOOP, GatewayLab.port)).socket()) {
            first.setSoTimeout(1200);
            first.setTcpNoDelay(true);
            int client = first.getLocalPort();
            LateReplies.Block initial = new LateReplies.Block(900, (size-5)/2);
            peer.request(first, initial);
            GatewayLab.require(established(client) == 2, "initial pair missing");
            long before = resets();
            int queued = prepare(first, kind, initial.reply(1700));
            long start = System.nanoTime();
            if (kind.equals("split")) {
                GatewayLab.waitUntil(start + 120000000L);
                GatewayLab.gateway.writeData(initial.reply(1700));
            }
            GatewayLab.waitUntil(start + (wait - 100) * 1000000L);
            int pair = established(client);
            long resetCount = resets() - before;
            GatewayLab.waitUntil(start + wait * 1000000L);
            long elapsed = (System.nanoTime() - start) / 1000000L;
            boolean ok = retry(peer, 3100);
            String second = "-", extra = "-", after = "-";
            if (!ok) {
                GatewayLab.waitUntil(start + 2L * wait * 1000000L);
                boolean again = retry(peer, 3200);
                second = again ? "fresh" : "busy";
                if (!again) {
                    // Simulate a later unrelated arrival. No live probe is sent.
                    GatewayLab.gateway.writeData(EXTRA);
                    extra = "injected";
                    if (kind.equals("live")) {
                        GatewayLab.read(first, EXTRA);
                        extra = "received";
                    }
                    GatewayLab.waitUntil(start + 3L * wait * 1000000L);
                    after = retry(peer, 3300) ? "fresh" : "busy";
                }
            }
            GatewayLab.require(GatewayLab.tx.isEmpty(), "extra request");
            System.out.printf(Locale.ROOT, "RELEASE %s,%s,%d,%d,%d,%d,%d,%d,%d,%s,%s,%s,%s%n",
                    reader,kind,size,mode,wait,queued,pair,resetCount,elapsed,
                    ok ? "fresh" : "busy",second,extra,after);
        } finally {
            GatewayLab.gateway.disconnect();
        }
    }

    public static void main(String[] args) {
        try {
            GatewayLab.require(args.length == 5, "arguments");
            run(args[0], args[1], Integer.parseInt(args[2]), Integer.parseInt(args[3]),
                Integer.parseInt(args[4]));
            System.exit(0);
        } catch (Throwable e) {
            e.printStackTrace();
            System.exit(1);
        }
    }
}
