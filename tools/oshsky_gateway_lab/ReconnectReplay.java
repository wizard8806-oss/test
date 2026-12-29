import java.net.Socket;

/** Capture delivery times through a loopback-only Gateway component. The
 *  two synthetic replies have different markers for scoring after the trial.
 *  Continue to record after the first reply, even if a client would publish it.
 */
public final class ReconnectReplay {
    static final LateReplies.Block FIRST = new LateReplies.Block(132, 4);

    static long ms(long start) {
        return (System.nanoTime() - start) / 1000000L;
    }

    static long emit(Socket client, long start, long deadline, int marker) throws Exception {
        GatewayLab.waitUntil(deadline);
        byte[] data = FIRST.reply(marker);
        GatewayLab.gateway.writeData(data);
        GatewayLab.read(client, data);
        return ms(start);
    }

    static void trial(int wait, int old, int fresh) throws Exception {
        GatewayLab.require(wait == 0 || wait == 200, "wait");
        GatewayLab.require(old == -1 || (old >= 2900 && old <= 4250), "old");
        GatewayLab.require(fresh == -1 || (fresh >= 120 && fresh <= 600), "fresh");
        GatewayLab.stock();
        EveningReplay.Observer peer = new EveningReplay.Observer();
        GatewayLab.init(0, peer);
        try {
            try (Socket previous = GatewayLab.client()) {
                peer.request(previous, FIRST);
            }
            long start = System.nanoTime();
            long oldAt = start + old * 1000000L;
            if (old >= 0 && old < 3000)
                EveningReplay.inject(start, old, FIRST.reply(1000), null);
            GatewayLab.waitUntil(start + 3000000000L);
            try (Socket client = GatewayLab.client()) {
                long connected = System.nanoTime();
                long retry = (connected - start) / 1000000L;
                long staleRx = -1, freshRx = -1;
                GatewayLab.require(retry >= 3000 && retry < 3025, "reconnect timing");
                // Watch for any delivery after reconnect but before transmission.
                if (old >= 3000 && old < 3000 + wait)
                    staleRx = emit(client, start, oldAt, 1000);
                GatewayLab.waitUntil(connected + wait * 1000000L);
                long tx = peer.request(client, FIRST);
                long sent = (tx-start)/1000000L;
                GatewayLab.require(sent >= retry+wait && sent < retry+wait+20, "read timing");
                long freshAt = tx + fresh * 1000000L;
                boolean pending = old >= 3000 + wait;
                if (pending && (fresh < 0 || oldAt <= freshAt))
                    staleRx = emit(client, start, oldAt, 1000);
                if (fresh >= 0)
                    freshRx = emit(client, start, freshAt, 3000);
                if (pending && fresh >= 0 && oldAt > freshAt)
                    staleRx = emit(client, start, oldAt, 1000);
                Thread.sleep(35);
                GatewayLab.require(client.getInputStream().available() == 0 &&
                                   GatewayLab.tx.isEmpty(), "extra traffic");
                System.out.printf("TRACE %d,%d,%d,%d,%d,%d,%d%n",
                                  wait,old,fresh,retry,sent,staleRx,freshRx);
            }
        } finally {
            GatewayLab.gateway.disconnect();
        }
    }

    public static void main(String[] args) {
        try {
            GatewayLab.require(args.length == 3, "arguments");
            trial(Integer.parseInt(args[0]), Integer.parseInt(args[1]), Integer.parseInt(args[2]));
            System.exit(0);
        } catch (Throwable e) {
            e.printStackTrace();
            System.exit(1);
        }
    }
}
