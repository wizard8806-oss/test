import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.channels.SocketChannel;
import java.util.Arrays;
import java.util.Locale;

/** Shape-only replay of short batches. The bytes are arbitrary artificial data.
 *  Uses the same isolated server and confirmation of forwarding as ReleaseReplay.
 */
public final class ShortReplay {
    static void run(String reader, int expected, int prefix, String action, int wait,
                    String policy, int attempts) throws Exception {
        GatewayLab.require(reader.matches("stream|channel"), "reader");
        GatewayLab.require((expected == 7 && prefix == 2) ||
                (prefix == 1 && (expected == 9 || expected == 41 || expected == 57)), "shape");
        GatewayLab.require(action.matches("close|finish|read"), "action");
        GatewayLab.require(wait == 3000 || wait == 10000, "wait");
        GatewayLab.require(policy.matches("keep|replace|duplicate"), "policy");
        GatewayLab.require(attempts == 1 || attempts == 12 && policy.equals("keep"), "attempts");
        boolean duplicate = policy.equals("duplicate");
        GatewayLab.stock();
        EveningReplay.Observer peer = new EveningReplay.Observer();
        GatewayLab.init(policy.equals("keep") ? 0 : 1, peer);
        try (Socket first = reader.equals("stream") ? GatewayLab.client() :
                SocketChannel.open(new InetSocketAddress(GatewayLab.LOOP, GatewayLab.port)).socket()) {
            first.setSoTimeout(1200);
            first.setTcpNoDelay(true);
            int port = first.getLocalPort();
            if (duplicate) {
                // An earlier answer to exactly the same four-word query.
                peer.request(first, ReleaseReplay.AFTER);
                byte[] old = ReleaseReplay.AFTER.reply(1000);
                GatewayLab.gateway.writeData(old);
                GatewayLab.read(first, old);
            }
            peer.request(first, new LateReplies.Block(900, (expected - 5)/2));
            GatewayLab.require(ReleaseReplay.established(port) == 2, "initial pair");
            byte[] batch = new byte[expected - 1];
            Arrays.fill(batch, (byte)0x55);
            if (prefix == 1) batch[0] = 0;
            GatewayLab.gateway.writeData(batch);
            GatewayLab.read(first, Arrays.copyOf(batch, prefix));
            int left = batch.length - prefix;
            long deadline = System.nanoTime() + 500000000L;
            while (first.getInputStream().available() < left && System.nanoTime() < deadline)
                Thread.sleep(1);
            GatewayLab.require(first.getInputStream().available() == left, "pending bytes");
            long before = ReleaseReplay.resets();
            if (!action.equals("close")) {
                if (action.equals("finish")) first.shutdownOutput();
                GatewayLab.read(first, Arrays.copyOfRange(batch,prefix,batch.length));
                if (action.equals("finish"))
                    GatewayLab.require(first.getInputStream().read() == -1, "no EOF");
            }
            first.close();
            long start = System.nanoTime();
            GatewayLab.waitUntil(start + (wait - 90L) * 1000000L);
            int endpoints = ReleaseReplay.established(port);
            long resets = ReleaseReplay.resets() - before;
            GatewayLab.waitUntil(start + wait * 1000000L);
            long elapsed = (System.nanoTime()-start)/1000000L;
            // In the duplicate case the new answer is lost and the prior
            // answer is delivered again instead. Test delivery, not display.
            boolean ok = ReleaseReplay.retry(peer,duplicate ? 1000 : 3100);
            int refusals = ok ? 0 : 1;
            for (int attempt=2; !ok && attempt<=attempts; attempt++) {
                GatewayLab.waitUntil(start + (attempt * (long)wait - 90L) * 1000000L);
                GatewayLab.require(ReleaseReplay.established(port) == 0, "old pair returned");
                GatewayLab.waitUntil(start + attempt * (long)wait * 1000000L);
                ok = ReleaseReplay.retry(peer,3100);
                if (!ok) refusals++;
            }
            String after = "-";
            if (!ok) {
                // Only the simulator provides an extra arrival for the old channel.
                GatewayLab.gateway.writeData(ReleaseReplay.EXTRA);
                GatewayLab.waitUntil(start + (attempts+1L) * wait * 1000000L);
                after = ReleaseReplay.retry(peer,3200) ? "fresh" : "busy";
            }
            GatewayLab.require(GatewayLab.tx.isEmpty(), "extra request");
            System.out.printf(Locale.ROOT, "SHORT %s,%d,%d,%d,%d,%s,%d,%d,%d,%d,%s,%s,%s,%d,%d%n",
                    reader,expected,batch.length,prefix,left,action,wait,elapsed,endpoints,resets,
                    ok ? (duplicate ? "old" : "fresh") : "busy",after,policy,attempts,refusals);
        } finally {
            GatewayLab.gateway.disconnect();
        }
    }
    public static void main(String[] args) {
        try {
            run(args[0], Integer.parseInt(args[1]), Integer.parseInt(args[2]), args[3],
                    Integer.parseInt(args[4]), args[5], Integer.parseInt(args[6]));
            System.exit(0);
        } catch (Throwable t) {
            t.printStackTrace();
            System.exit(1);
        }
    }
}
