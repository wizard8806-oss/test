import java.net.Socket;
import java.net.SocketException;

/** Loopback-only control. A test client stays open after a partial response.
 *  The first retry and the two boundary retries use 3 s. Only the intervening
 *  rejection count is reproduced, without simulating 78 minutes of wall time.
 */
public final class BusyReconnect {
    static final LateReplies.Block FIRST = ReconnectReplay.FIRST;

    static void rejected() throws Exception {
        try (Socket retry = GatewayLab.client()) {
            try {
                LateReplies.send(retry, FIRST);
            } catch (SocketException e) {
                // A rejected client may be closed before its write.
            }
            GatewayLab.require(GatewayLab.closed(retry), "retry not closed");
            GatewayLab.require(GatewayLab.tx.isEmpty(), "unexpected forward");
        }
    }

    static void retryAfter(long start) throws Exception {
        GatewayLab.waitUntil(start + 3000000000L);
    }

    static void trial(int mode) throws Exception {
        GatewayLab.stock();
        EveningReplay.Observer peer = new EveningReplay.Observer();
        GatewayLab.init(mode, peer);
        try (Socket old = GatewayLab.client()) {
            peer.request(old, FIRST);
            byte[] zero = {0};
            GatewayLab.gateway.writeData(zero);
            GatewayLab.read(old, zero);
            long start = System.nanoTime();
            retryAfter(start);
            if (mode == 0) {
                rejected();
                long first = ReconnectReplay.ms(start);
                for (int i = 1; i < 449; i++) {
                    Thread.sleep(5);
                    rejected();
                }
                // The real single byte was not recorded. This arbitrary value
                // is delivered only to an artificial, still reading client.
                byte[] extra = {0x59};
                GatewayLab.gateway.writeData(extra);
                GatewayLab.read(old, extra);
                long afterByte = System.nanoTime();
                retryAfter(afterByte);
                rejected();
                long refused = ReconnectReplay.ms(afterByte);
                old.close();
                long released = System.nanoTime();
                retryAfter(released);
                try (Socket next = GatewayLab.client()) {
                    long tx = peer.request(next, FIRST);
                    long fresh = ReconnectReplay.emit(next, released, tx + 266000000L, 3000);
                    System.out.printf("BUSY first=%d refused=449 extra=old next_refused=%d " +
                            "after_close_tx=%d fresh=%d%n", first, refused, (tx-released)/1000000L, fresh);
                }
            } else {
                try (Socket next = GatewayLab.client()) {
                    long tx = peer.request(next, FIRST);
                    long duplicate = ReconnectReplay.emit(next, start, tx + 50000000L, 1000);
                    long fresh = ReconnectReplay.emit(next, start, tx + 600000000L, 3000);
                    GatewayLab.require(GatewayLab.closed(old), "previous client still open");
                    System.out.printf("REPLACED tx=%d old_on_new=%d fresh=%d%n",
                            (tx-start)/1000000L, duplicate, fresh);
                }
            }
            GatewayLab.require(GatewayLab.tx.isEmpty(), "extra request");
        } finally {
            GatewayLab.gateway.disconnect();
        }
    }

    public static void main(String[] args) {
        try {
            GatewayLab.require(args.length == 1 && args[0].matches("[01]"), "mode");
            trial(Integer.parseInt(args[0]));
            System.exit(0);
        } catch (Throwable e) {
            e.printStackTrace();
            System.exit(1);
        }
    }
}
