import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.util.Arrays;

/** Synthetic read peer for bridge_client, one process per isolated trial.
 *  Observe actual uplink forwarding, not just acceptance of a TCP connection.
 */
public final class BridgeReplay {
    static LateReplies.Block block(int bytes) {
        return new LateReplies.Block(132, (bytes - 5) / 2);
    }

    static void sendInitial(LateReplies.Block initial, String fault, int size, int gap) throws Exception {
        byte[] body = initial.reply(fault.matches("old|repeat") ? 1000 : 3000);
        if (fault.equals("short") || fault.equals("abort")) {
            // Only the batch lengths and, except for 6/7, first zero are known.
            byte[] shortBatch = Arrays.copyOf(body, size - 1);
            if (size != 7) {
                System.arraycopy(body, 0, shortBatch, 1, size - 2);
                shortBatch[0] = 0;
            }
            GatewayLab.gateway.writeData(shortBatch);
        } else if (fault.matches("joined|drop|corrupt|repeat|trailing")) {
            byte[] extra = new byte[size + 1];
            System.arraycopy(body, 0, extra, fault.equals("trailing") ? 0 : 1, size);
            if (fault.equals("corrupt")) extra[extra.length - 1] ^= 1;
            GatewayLab.gateway.writeData(extra);
        } else if (fault.equals("normal")) {
            GatewayLab.gateway.writeData(body);
        } else {
            GatewayLab.gateway.writeData(new byte[]{0});
            if (fault.equals("badcrc")) body[body.length-1] ^= 1;
            if (!fault.equals("lone")) CombinedReplay.emit(System.nanoTime(), gap, body);
            if (fault.equals("double"))
                CombinedReplay.emit(System.nanoTime(), 100, initial.reply(1000));
        }
    }

    // Only lengths and times were recorded. Both payload and suffix are invented.
    static void burst(long first, LateReplies.Block initial, int size, boolean tail) throws Exception {
        CombinedReplay.emit(first, size == 57 ? 269 : 277, new byte[]{0});
        CombinedReplay.emit(first, size == 57 ? 342 : 344, initial.reply(3000));
        if (tail) CombinedReplay.emit(first, 602, new byte[]{0x7f});
    }

    // Only the interval from the first forward was observed. Client lifetime,
    // lengths and reply contents are independent experimental variables.
    static void fromForward(long first, LateReplies.Block old, LateReplies.Block next,
                            String follow) throws Exception {
        long closedNotice = (System.nanoTime() - first) / 1000000L;
        long injection = -1;
        if (!follow.startsWith("clean")) {
            GatewayLab.waitUntil(first + 6622000000L);
            injection = (System.nanoTime() - first) / 1000000L;
            GatewayLab.gateway.writeData(old.reply(1000));
        }
        long tx = GatewayLab.forwarded(11000);
        System.out.println(tx > 0 ? "FORWARDED" : "NOT_FORWARDED");
        System.out.println("TIMING " + closedNotice + " " + injection
                + " " + (tx == 0 ? -1 : (tx-first)/1000000L));
        if (tx > 0 && !follow.equals("late39")) {
            GatewayLab.require(System.nanoTime() < tx + 319000000L, "missed fresh slot");
            CombinedReplay.emit(tx, 319, next.reply(3200));
        }
    }

    // The only variable in each pair is when the source took its sample.
    // No provenance bit, packet ID or clock is encoded in the reply.
    static void twin(LateReplies.Block block, byte[] saved, int gap) throws Exception {
        long sent = CombinedReplay.sent(13000);
        byte[] reply = saved != null ? saved : block.reply(3200);
        System.out.println("FORWARDED");
        int prefix = gap == 945 ? 252 : gap == 1214 ? 5 : 319 - gap;
        if (gap > 0) CombinedReplay.emit(sent, prefix, new byte[]{0});
        CombinedReplay.emit(sent, prefix + gap, reply);
    }

    static void run(String fault, int size, int gap, String follow) throws Exception {
        GatewayLab.require(Arrays.asList(7,9,13,15,17,23,25,37,39,41,45,57).contains(size), "size");
        boolean elapsed = fault.equals("elapsed");
        boolean burst = fault.matches("burst|burstTail");
        boolean twins = fault.matches("twinOld|twinNew");
        boolean longTwin = twins && size == 9 && (gap == 945 || gap == 1214);
        GatewayLab.require(elapsed ? gap == 3300 || gap == 3522 || gap == 5000
                                   : (gap >= 0 && gap <= 900) || longTwin, "gap");
        boolean delayed = fault.equals("silent");
        if (twins) {
            GatewayLab.require(follow.equals("same") && (
                    (size == 23 || size == 37 || size == 39) && gap == 0 ||
                    size == 57 && gap == 73 || size == 7 && gap == 67 || longTwin), "twins");
        } else if (burst) {
            GatewayLab.require((size == 57 && gap == 73 && fault.equals("burst") ||
                                size == 7 && gap == 67) && follow.matches("none|history"), "burst");
        } else if (elapsed) {
            GatewayLab.require(size == 39 && follow.matches("late39|both39|clean39|control27|clean27"),
                    "elapsed fixture");
        } else if (delayed) {
            GatewayLab.require(size == 39 && gap == 0 &&
                    follow.matches("late39|clean39|late27|control27"), "late fixture");
        } else {
            GatewayLab.require(fault.matches("short|zero|badcrc|normal|lone|double|abort|old|joined|drop|corrupt|repeat|trailing"), "fault");
            GatewayLab.require(follow.matches("none|fresh|before|after|same|wrong|direct"), "follow");
        }
        GatewayLab.stock();
        GatewayLab.port = LateReplies.LAB_PORT;
        EveningReplay.Observer peer = new EveningReplay.Observer();
        LateReplies.Block initial = block(size);
        LateReplies.Block next = block(follow.equals("same") || follow.endsWith("39") ? size : 27);
        peer.expected = initial.query;
        GatewayLab.init(0, peer);
        try {
            BufferedReader control = new BufferedReader(new InputStreamReader(System.in, "US-ASCII"));
            System.out.println("READY");
            long first = CombinedReplay.sent(3000);
            byte[] saved = fault.equals("twinOld") ? initial.reply(3200) : null;
            peer.expected = next.query;
            if (burst) burst(first, initial, size, fault.equals("burstTail"));
            else if (!delayed && !elapsed && !twins) sendInitial(initial, fault, size, gap);
            GatewayLab.require("closed".equals(control.readLine()), "end of first exchange");
            if (twins) {
                twin(next, saved, gap);
            } else if (elapsed) {
                fromForward(first, initial, next, follow);
            } else if (delayed) {
                // Preserve only the measured 6630 ms from disappearance to reception.
                // Clean control: the new reply, unlike the late one, requires a new query.
                long closed = System.nanoTime();
                if (!follow.equals("clean39"))
                    CombinedReplay.emit(closed, 6630, initial.reply(1000));
                long tx = CombinedReplay.sent(13000);
                System.out.println("FORWARDED");
                if (follow.equals("clean39")) {
                    GatewayLab.require(tx >= closed && tx < closed + 6630000000L, "control timing");
                    CombinedReplay.emit(closed, 6630, next.reply(3200));
                }
                if (follow.equals("control27")) {
                    GatewayLab.require(tx > closed + 6630000000L, "control after delay");
                    CombinedReplay.emit(tx, 319, next.reply(3200));
                }
            } else if (!burst && !follow.equals("none")) {
                long tx = GatewayLab.forwarded(13000);
                if (tx > 0) {
                    System.out.println("FORWARDED");
                    if (follow.equals("before") || follow.equals("wrong") || follow.equals("same"))
                        CombinedReplay.emit(tx, 100, initial.reply(1000));
                    if (!follow.equals("wrong") && !follow.equals("same"))
                        CombinedReplay.emit(tx, 255, next.reply(3200));
                    if (follow.equals("after"))
                        CombinedReplay.emit(tx, 365, initial.reply(1000));
                } else {
                    GatewayLab.require(follow.equals("direct"), "missing retry");
                    System.out.println("NOT_FORWARDED");
                }
            }
            GatewayLab.require("done".equals(control.readLine()), "end of trial");
            GatewayLab.require(GatewayLab.tx.isEmpty(), "extra query");
            System.out.println("DONE");
        } finally {
            GatewayLab.gateway.disconnect();
        }
    }

    public static void main(String[] args) {
        try {
            GatewayLab.require(args.length == 4, "arguments");
            run(args[0], Integer.parseInt(args[1]), Integer.parseInt(args[2]), args[3]);
            System.exit(0);
        } catch (Throwable t) {
            t.printStackTrace();
            System.exit(1);
        }
    }
}
