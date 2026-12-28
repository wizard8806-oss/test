/** One simulated FC03 fault in profile B, followed through the counter group.
 *  Run only inside an isolated loopback namespace, without a real uplink.
 *  Input sizes, timing and artificial data have no dependency on a live system.
 */
public final class CombinedReplay {
    static final int[] SIZES = {13,57,45,57,9,23,11,7,37,15,7,57,39,9,17,41,25,45};
    static final int COUNTER = 13;
    static final int NORMAL_MS = 319;

    static LateReplies.Block block(int pos) {
        return new LateReplies.Block(100 + 32 * pos, (SIZES[pos - 1] - 5) / 2);
    }

    static long sent(int wait) throws Exception {
        long t = GatewayLab.forwarded(wait);
        GatewayLab.require(t > 0, "missing read");
        return t;
    }

    static void emit(long t, int delay, byte[] data) throws Exception {
        EveningReplay.inject(t, delay, data, null);
    }

    static void run(int pos, int first, int gap, String kind, int seconds) throws Exception {
        GatewayLab.require(pos >= 1 && pos <= 18 && first > 0 && gap > 0 &&
                           first <= 1000 && gap <= 1000, "fault");
        GatewayLab.require(kind.matches("fresh|cycle|crc|cross|late|fixed") &&
                           (seconds == 3 || seconds == 10), "case");
        GatewayLab.stock();
        GatewayLab.port = LateReplies.LAB_PORT;
        EveningReplay.Observer peer = new EveningReplay.Observer();
        peer.expected = block(pos).query;
        GatewayLab.init(0, peer); // original policy, previous test client closes
        try {
            System.out.println("READY");
            long t = sent(3000);
            emit(t, first, new byte[]{0});
            boolean retry = !kind.equals("fresh") && !kind.equals("cycle");
            int next = retry ? 1 : pos % 18 + 1;
            peer.expected = block(next).query;
            byte[] body = block(pos).reply(kind.equals("cycle") ? 1000 : 3000);
            if (retry) body[body.length-1] ^= 1;
            emit(t, first + gap, body);
            long failure = System.nanoTime();
            // A delayed duplicate 3.15 s after rejection can land in the
            // reconnect window only for the shorter of the two waits.
            if (kind.equals("fixed") && seconds == 10)
                emit(failure, 3150, block(pos).reply(1000));
            if (!kind.equals("cycle") && (retry || pos != COUNTER)) {
                for (int i = 0; i < 18; i++) {
                    long read = sent(i == 0 && retry ? 13000 : 3500);
                    if (retry && i == 0) {
                        long elapsed = (read - failure) / 1000000L;
                        GatewayLab.require(Math.abs(elapsed - seconds * 1000L) < 450, "retry interval");
                        if (kind.equals("fixed") && seconds == 3)
                            emit(failure, 3150, block(pos).reply(1000));
                        if (kind.equals("late")) emit(read, 150, block(pos).reply(1000));
                        if (kind.equals("cross")) emit(read, 150, block(1).reply(1000));
                    }
                    peer.expected = block(next % 18 + 1).query;
                    emit(read, NORMAL_MS, block(next).reply(3000 + next));
                    if (next == COUNTER || (retry && i == 0 &&
                        (kind.equals("late") || kind.equals("cross") ||
                        (kind.equals("fixed") && seconds == 3)))) break;
                    next = next % 18 + 1;
                }
            }
            Thread.sleep(120);
            GatewayLab.require(GatewayLab.tx.isEmpty(), "extra read");
            System.out.println("DONE");
        } finally {
            GatewayLab.gateway.disconnect();
        }
    }

    public static void main(String[] args) {
        try {
            GatewayLab.require(args.length == 5, "arguments");
            run(Integer.parseInt(args[0]), Integer.parseInt(args[1]), Integer.parseInt(args[2]),
                args[3], Integer.parseInt(args[4]));
            System.exit(0);
        } catch(Throwable e) {
            e.printStackTrace();
            System.exit(1);
        }
    }
}
